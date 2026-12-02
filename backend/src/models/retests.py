"""PostgreSQL access for drift calibration and retest orders."""
from uuid import uuid4

from psycopg.types.json import Jsonb


SHIFT_SUMMARY = "id, name, capacity, next_seq, created_by, created_at"
ORDER_SUMMARY = (
    "id, shift_id, instrument, dataset_id, state, basis_version, confirmed_seq, "
    "original_segment, segment, basis, prior_order_id, withdrawn_reason, "
    "created_by, created_at, accepted_at, withdrawn_at"
)


# --- shifts -----------------------------------------------------------------

def insert_shift(conn, name, capacity, actor_id):
    return conn.execute(
        f"INSERT INTO retest_shifts(id, name, capacity, created_by) VALUES (%s,%s,%s,%s) "
        f"RETURNING {SHIFT_SUMMARY}",
        (uuid4(), name, capacity, actor_id),
    ).fetchone()


def get_shift(conn, shift_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT * FROM retest_shifts WHERE id=%s{suffix}", (shift_id,)).fetchone()


def get_shift_by_name(conn, name):
    return conn.execute(f"SELECT {SHIFT_SUMMARY} FROM retest_shifts WHERE name=%s", (name,)).fetchone()


def list_shifts(conn, limit, offset):
    return conn.execute(
        f"SELECT {SHIFT_SUMMARY} FROM retest_shifts ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def take_seq(conn, shift_id):
    """Reserve the next confirmed sequence number under the held shift lock."""
    row = conn.execute(
        "UPDATE retest_shifts SET next_seq = next_seq + 1 WHERE id=%s RETURNING next_seq", (shift_id,),
    ).fetchone()
    return int(row["next_seq"])


# --- calibrations -----------------------------------------------------------

def insert_calibration(conn, shift_id, record, confirmed_seq, actor_id):
    return conn.execute(
        """INSERT INTO retest_calibrations(
               id, shift_id, calibration_id, bench, slope_low, slope_high, confirmed_seq, created_by
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (shift_id, calibration_id) DO NOTHING
           RETURNING id, calibration_id""",
        (uuid4(), shift_id, record["calibration_id"], record["bench"],
         record["slope_low"], record["slope_high"], confirmed_seq, actor_id),
    ).fetchone()


def get_calibration(conn, shift_id, calibration_id):
    return conn.execute(
        "SELECT * FROM retest_calibrations WHERE shift_id=%s AND calibration_id=%s",
        (shift_id, calibration_id),
    ).fetchone()


def list_calibrations(conn, shift_id):
    return conn.execute(
        """SELECT calibration_id, bench, slope_low, slope_high, confirmed_seq, created_at
           FROM retest_calibrations WHERE shift_id=%s ORDER BY confirmed_seq, calibration_id""",
        (shift_id,),
    ).fetchall()


# --- orders -----------------------------------------------------------------

def insert_order(conn, shift_id, instrument, dataset_id, original_segment, segment, basis,
                 prior_order_id, confirmed_seq, basis_version, actor_id):
    return conn.execute(
        """INSERT INTO retest_orders(
               id, shift_id, instrument, dataset_id, state, basis_version, confirmed_seq,
               original_segment, segment, basis, prior_order_id, created_by
           ) VALUES (%s,%s,%s,%s,'pending',%s,%s,%s,%s,%s,%s,%s)
           RETURNING """ + ORDER_SUMMARY,
        (uuid4(), shift_id, instrument, dataset_id, basis_version, confirmed_seq,
         Jsonb(original_segment), Jsonb(segment), Jsonb(basis), prior_order_id, actor_id),
    ).fetchone()


def get_order(conn, order_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT {ORDER_SUMMARY} FROM retest_orders WHERE id=%s{suffix}", (order_id,)).fetchone()


def list_orders(conn, shift_id):
    return conn.execute(
        f"SELECT {ORDER_SUMMARY} FROM retest_orders WHERE shift_id=%s ORDER BY confirmed_seq, id",
        (shift_id,),
    ).fetchall()


def pending_orders(conn, shift_id):
    return conn.execute(
        f"SELECT {ORDER_SUMMARY} FROM retest_orders WHERE shift_id=%s AND state='pending' "
        "ORDER BY instrument",
        (shift_id,),
    ).fetchall()


def accepted_orders(conn, shift_id):
    """Accepted orders (they keep their original segment and shift slot)."""
    return conn.execute(
        f"SELECT {ORDER_SUMMARY} FROM retest_orders WHERE shift_id=%s AND state='accepted' "
        "ORDER BY confirmed_seq, id",
        (shift_id,),
    ).fetchall()


def active_dataset(conn, shift_id):
    """The dataset carried by the most recently dispatched batch's orders."""
    row = conn.execute(
        "SELECT dataset_id FROM retest_orders WHERE shift_id=%s ORDER BY confirmed_seq DESC, id DESC LIMIT 1",
        (shift_id,),
    ).fetchone()
    return row["dataset_id"] if row else None


def latest_basis_version(conn, shift_id, instrument):
    row = conn.execute(
        "SELECT max(basis_version) AS version FROM retest_orders WHERE shift_id=%s AND instrument=%s",
        (shift_id, instrument),
    ).fetchone()
    return int(row["version"]) if row and row["version"] is not None else -1


def mark_accepted(conn, order_id):
    return conn.execute(
        "UPDATE retest_orders SET state='accepted', accepted_at=now() "
        "WHERE id=%s AND state='pending' RETURNING " + ORDER_SUMMARY,
        (order_id,),
    ).fetchone()


def mark_withdrawn(conn, order_id, reason):
    return conn.execute(
        "UPDATE retest_orders SET state='withdrawn', withdrawn_reason=%s, withdrawn_at=now() "
        "WHERE id=%s AND state='pending' RETURNING " + ORDER_SUMMARY,
        (reason, order_id),
    ).fetchone()


def record_event(conn, shift_id, order_id, action, confirmed_seq, details):
    conn.execute(
        "INSERT INTO retest_order_events(shift_id, order_id, action, confirmed_seq, details) "
        "VALUES (%s,%s,%s,%s,%s)",
        (shift_id, order_id, action, confirmed_seq, Jsonb(details)),
    )


def list_events(conn, shift_id, limit, offset):
    return conn.execute(
        """SELECT id, order_id, action, confirmed_seq, details, created_at
           FROM retest_order_events WHERE shift_id=%s ORDER BY id DESC LIMIT %s OFFSET %s""",
        (shift_id, limit, offset),
    ).fetchall()
