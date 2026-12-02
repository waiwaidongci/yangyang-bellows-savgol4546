# 主探头漂移标定 · 班次复测派单回读（bellows-drift-shift-20261202）

- 固定种子：20891；当班台架名额 capacity = 5
- 沿用原平滑（Savitzky–Golay 二次）与放行门槛 `reference_rmse_ratio ≤ 0.85`
- 主探头真实漂移：quiet_a -0.3 Pa/s、quiet_b 0.22 Pa/s；各曲线首秒为无偏锚点
- 区段重合要求：同一曲线上连续 ≥ 2 秒

## 一、标定补录前（无标定基线）

派出 5 单，未入选 4 台候选。
- ACC-05：严重度 45.476514 Pa，区段 trace-09 第 2–7 秒（45.476514 Pa）
- ACC-02：严重度 43.154258 Pa，区段 trace-03 第 2–7 秒（43.154258 Pa）
- ACC-08：严重度 42.074629 Pa，区段 trace-15 第 2–7 秒（42.074629 Pa）
- ACC-09：严重度 41.261143 Pa，区段 trace-18 第 2–7 秒（41.261143 Pa）
- ACC-06：严重度 38.596657 Pa，区段 trace-12 第 2–7 秒（38.596657 Pa）
- 已接单冻结：**ACC-05** 保留原区段 trace-09 第 2–7 秒（45.476514 Pa），占用当班 1 个名额

## 二、晚到标定造成冲突（未接旧单撤回）

- 标定区间：{'quiet_a': [-0.45, -0.15], 'quiet_b': [0.55, 0.95]}
- 每种校正都要达标：全部校正过门槛 = **False**
  - 校正 `quiet_a:high,quiet_b:high`：ratio=0.86772716，过门槛=False
  - 校正 `quiet_a:high,quiet_b:low`：ratio=0.69629019，过门槛=True
  - 校正 `quiet_a:low,quiet_b:high`：ratio=0.86680461，过门槛=False
  - 校正 `quiet_a:low,quiet_b:low`：ratio=0.69175085，过门槛=True
- 剩余名额 4（已接 1）
- 本步不派新单。
- 校正后仍不过门槛：ACC-01, ACC-02, ACC-03, ACC-04, ACC-06, ACC-07, ACC-08, ACC-09

## 三、补录收窄后按剩余名额重排

- 标定区间：{'quiet_a': [-0.45, -0.15], 'quiet_b': [0.1, 0.35]}
- 每种校正都要达标：全部校正过门槛 = **True**
  - 校正 `quiet_a:high,quiet_b:high`：ratio=0.56891197，过门槛=True
  - 校正 `quiet_a:high,quiet_b:low`：ratio=0.55786175，过门槛=True
  - 校正 `quiet_a:low,quiet_b:high`：ratio=0.5594949，过门槛=True
  - 校正 `quiet_a:low,quiet_b:low`：ratio=0.54791959，过门槛=True
- 剩余名额 4（已接 1）
- 新派 ACC-09：严重度 43.011143 Pa，区段 trace-18 第 2–7 秒（43.011143 Pa），原区段 trace-18 第 2–7 秒（41.261143 Pa）
- 新派 ACC-08：严重度 41.324629 Pa，区段 trace-15 第 2–7 秒（41.324629 Pa），原区段 trace-15 第 2–7 秒（42.074629 Pa）
- 新派 ACC-06：严重度 40.346657 Pa，区段 trace-12 第 2–7 秒（40.346657 Pa），原区段 trace-12 第 2–7 秒（38.596657 Pa）
- 新派 ACC-03：严重度 40.091571 Pa，区段 trace-06 第 2–7 秒（40.091571 Pa），原区段 trace-06 第 2–7 秒（38.341571 Pa）
- 最严重区段不能与原区段连续重合 ≥2 秒：ACC-02
- 名额内未能对每种校正都入选：ACC-01, ACC-04, ACC-07

## 四、回读要点

- 已接单保留原区段与占用名额；晚到标定补录后未接旧单一律撤回并记录原区段。
- 回读旧单可见原区段 `original_segment` 与判定依据 `basis`（校正列举、每种的 ratio、区段与重合秒数）。
- 确认先后由班次行锁与 `confirmed_seq` 串行化，并发补录与接单不会互相覆盖。
