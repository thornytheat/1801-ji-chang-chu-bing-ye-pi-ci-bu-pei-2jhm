# 深度登记 · AI/ML

## 功能模块

| 模块 ID | 职责 | 算法与约束 | 核心实现 | 独立测试 |
| --- | --- | --- | --- | --- |
| M1 | blend_ticket · 单据规范校验、同版冲突隔离和来源对账 | 机坪配液任务 | `src/glycol_watch/blend_ticket/service.py` | `tests/test_blend_ticket.py` |
| M2 | glycol_ledger · 按收件与标签成熟时点分别回放三套时间窗 | 机坪配液任务 | `src/glycol_watch/glycol_ledger/service.py` | `tests/test_glycol_ledger.py` |
| M3 | frost_curve · 按工艺派生指标、锁定训练窗口尺度和异常边界 | 机坪配液任务 | `src/glycol_watch/frost_curve/service.py` | `tests/test_frost_curve.py` |
| M4 | refill_fit · 训练主模型、逐单推断并留存可追溯参数 | 机坪配液任务 | `src/glycol_watch/refill_fit/service.py` | `tests/test_refill_fit.py` |
| M5 | mix_validation · 使用独立校准与留出窗，报告区间覆盖和历史基线 | 机坪配液任务 | `src/glycol_watch/mix_validation/service.py` | `tests/test_mix_validation.py` |
| M6 | tow_drift · 按历史分桶和工位构成报告分布变化 | 机坪配液任务 | `src/glycol_watch/tow_drift/service.py` | `tests/test_tow_drift.py` |
| M7 | tanker_load · 按多条状态约束和可用容量形成处置单 | 机坪配液任务 | `src/glycol_watch/tanker_load/service.py` | `tests/test_tanker_load.py` |
| M8 | dispatch_receipt · 原子签发、并发拦截和 CSV 守恒导出 | 机坪配液任务 | `src/glycol_watch/dispatch_receipt/service.py` | `tests/test_dispatch_receipt.py` |
| M9 | refill_gate · 分层收缩校准逐区补醇量区间，留出窗逐区闸门决定自动排车资格 | 机坪配液任务 | `src/glycol_watch/refill_gate/service.py` | `tests/test_refill_gate.py` |

## 陷阱登记

| TRAP | 输入情况 | 设计 | 实现 | 测试锚点 |
| --- | --- | --- | --- | --- |
| TRAP-14 | 同修订版本冲突 | 显式边界验证与可定位回执 | `src/glycol_watch/blend_ticket/service.py` | `tests/test_blend_ticket.py::test_revision_collision_quarantines_both` |
| TRAP-19 | 异常证据优先于容量条件 | 显式边界验证与可定位回执 | `src/glycol_watch/tanker_load/service.py` | `tests/test_tanker_load.py::test_rule_order_is_explicit_when_failures_overlap` |
| TRAP-23 | 迟到记录只有收件后才可见 | 显式边界验证与可定位回执 | `src/glycol_watch/glycol_ledger/service.py` | `tests/test_glycol_ledger.py::test_event_and_receipt_must_both_be_visible` |
| TRAP-24 | 分配总量与剩余容量守恒 | 显式边界验证与可定位回执 | `src/glycol_watch/tanker_load/service.py` | `tests/test_tanker_load.py::test_default_reservation_reconciles` |
| TRAP-32 | 恒定观测列稳健缩放 | 显式边界验证与可定位回执 | `src/glycol_watch/frost_curve/service.py` | `tests/test_frost_curve.py::test_zero_spread_is_well_defined` |
| TRAP-42 | 未来修订隔离 | 显式边界验证与可定位回执 | `src/glycol_watch/glycol_ledger/service.py` | `tests/test_glycol_ledger.py::test_future_correction_cannot_reach_training` |
| TRAP-43 | 空正例平均精确率 | 显式边界验证与可定位回执 | `src/glycol_watch/mix_validation/service.py` | `tests/test_mix_validation.py::test_class_prior_never_explodes` |
| TRAP-44 | 分布外警戒转人工 | 显式边界验证与可定位回执 | `src/glycol_watch/frost_curve/service.py` | `tests/test_frost_curve.py::test_ood_can_veto_a_high_point_forecast` |
| TRAP-53 | 逐笔与批量推断一致 | 显式边界验证与可定位回执 | `src/glycol_watch/refill_fit/service.py` | `tests/test_refill_fit.py::test_batch_and_singleton_agree` |
| TRAP-54 | 上游变化更新预览指纹 | 显式边界验证与可定位回执 | `src/glycol_watch/dispatch_receipt/service.py` | `tests/test_dispatch_receipt.py::test_changed_input_rejects_old_preview` |
| TRAP-61 | 小分区区间被几笔误差带动跳动 | 分层收缩 w=n/(n+K)，小样本向全场区间收缩并按 1/√n 膨胀半径 | `src/glycol_watch/refill_gate/service.py` | `tests/test_refill_gate.py::test_shrinkage_pulls_small_areas_toward_global_band` |
| TRAP-62 | 全场区间掩盖局部长期少估 | 样本充足区保留局部中位偏差修正，权重随样本量上升 | `src/glycol_watch/refill_gate/service.py` | `tests/test_refill_gate.py::test_shrinkage_pulls_small_areas_toward_global_band` |
| TRAP-63 | 校准截止后才确认的晚到补配参与校准 | 校准只取 ledger 校准窗已确认记录，LATE_DELIVERY 在回放阶段排除 | `src/glycol_watch/glycol_ledger/timeline.py` | `tests/test_refill_gate.py::test_late_refill_records_cannot_reach_calibration` |
| TRAP-64 | 无已确认补配量的区被误标为校准通过 | 借全场区间出预估但状态为 NO_LOCAL_EVIDENCE，自动排车资格关闭 | `src/glycol_watch/refill_gate/service.py` | `tests/test_refill_gate.py::test_area_without_confirmed_refill_keeps_estimate_but_never_passes` |
| TRAP-65 | 全场覆盖达标但某区反复超上限仍自动排车 | 留出窗逐区独立计超上限笔数，触线即 AREA_HOLDOUT_BREACH 暂停 | `src/glycol_watch/refill_gate/service.py` | `tests/test_refill_gate.py::test_repeated_upper_breach_pauses_area_even_when_global_coverage_passes` |
| TRAP-66 | 上游校准结论变化后旧试算仍可签发 | 分区校准与闸门结论纳入 data_key 指纹，旧指纹签发返回 409 | `src/glycol_watch/workflow.py` | `tests/test_refill_gate.py::test_upstream_calibration_change_invalidates_old_preview` |

## 对账与不变量规则

- 移动罐车剩余升数 = 已预留量 + 剩余量。
- 预览绑定输入数据、建模结果和容量参数。签发凭当前版本比较并返回可回放快照。
- 原始交付数量等于接收笔数和隔离笔数之和。
