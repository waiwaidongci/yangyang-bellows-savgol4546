-- Main-probe drift calibration and shift re-dispatch orders.
CREATE TABLE retest_shifts (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    capacity integer NOT NULL CHECK (capacity BETWEEN 0 AND 500),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    next_seq integer NOT NULL DEFAULT 0 CHECK (next_seq >= 0)
);

CREATE TABLE retest_calibrations (
    id uuid PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES retest_shifts(id) ON DELETE CASCADE,
    calibration_id text NOT NULL,
    bench text NOT NULL,
    slope_low double precision NOT NULL,
    slope_high double precision NOT NULL,
    confirmed_seq integer NOT NULL,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_id, calibration_id),
    CHECK (slope_low <= slope_high and slope_low BETWEEN -5 AND 5 and slope_high BETWEEN -5 AND 5)
);
CREATE INDEX retest_calibrations_shift ON retest_calibrations (shift_id, confirmed_seq, calibration_id);

CREATE TABLE retest_orders (
    id uuid PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES retest_shifts(id) ON DELETE CASCADE,
    instrument text NOT NULL,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    state text NOT NULL CHECK (state IN ('pending','accepted','withdrawn')),
    basis_version integer NOT NULL DEFAULT 0,
    confirmed_seq integer NOT NULL,
    original_segment jsonb NOT NULL CHECK (jsonb_typeof(original_segment) = 'object'),
    segment jsonb CHECK (segment IS NULL OR jsonb_typeof(segment) = 'object'),
    basis jsonb CHECK (basis IS NULL OR jsonb_typeof(basis) = 'object'),
    prior_order_id uuid REFERENCES retest_orders(id),
    withdrawn_reason text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    accepted_at timestamptz,
    withdrawn_at timestamptz,
    CHECK ((state = 'accepted') = (accepted_at IS NOT NULL)),
    CHECK ((state = 'withdrawn') = (withdrawn_at IS NOT NULL))
);
CREATE INDEX retest_orders_shift ON retest_orders (shift_id, state, confirmed_seq, id);
CREATE INDEX retest_orders_instrument ON retest_orders (shift_id, instrument, basis_version);

CREATE TABLE retest_order_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES retest_shifts(id) ON DELETE CASCADE,
    order_id uuid REFERENCES retest_orders(id) ON DELETE SET NULL,
    action text NOT NULL,
    confirmed_seq integer NOT NULL,
    details jsonb NOT NULL CHECK (jsonb_typeof(details) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX retest_order_events_shift ON retest_order_events (shift_id, id DESC);
