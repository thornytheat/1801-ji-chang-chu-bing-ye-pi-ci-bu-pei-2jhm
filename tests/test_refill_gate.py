from dataclasses import replace
from datetime import timedelta
import pytest

from glycol_watch.refill_gate.service import (
    deice_area_calibrations, deice_holdout_gates, deice_gate_lookup, deice_refine_candidates,
    deice_PRIOR_STRENGTH, deice_LOCAL_SUPPORT,
)
from glycol_watch.refill_gate.contracts import deice_AreaCalibration
from glycol_watch.profile import deice_AREA_NAMES


def deice_synth_pairs(session, area, specs):
    """以真实信号行为模板，构造 (raw_forecast, signal_row) 对；specs 为 (target, censored)。"""
    anchor = next(row for row in session.calibration_rows if row.area == area)
    return [(0.5, replace(anchor, reference=f'SYN-{i:03d}', target=target, censored=censored))
            for i, (target, censored) in enumerate(specs)]


def test_shrinkage_pulls_small_areas_toward_global_band(session):
    # 取舍核心：小分区向全场收缩，样本越多越接近独立分区结论。
    mapping = session.calibration
    area = deice_AREA_NAMES[0]
    small = deice_area_calibrations(deice_synth_pairs(session, area, [(10., False)] * 2), mapping)
    large = deice_area_calibrations(
        deice_synth_pairs(session, area, [(10., False)] * 40), mapping)
    small_rule = next(item for item in small if item.area == area)
    large_rule = next(item for item in large if item.area == area)
    assert small_rule.weight == pytest.approx(2 / (2 + deice_PRIOR_STRENGTH))
    assert large_rule.weight > small_rule.weight
    assert abs(large_rule.offset) > abs(small_rule.offset)
    # 同样的局部偏差，样本越少区间越宽（薄样本不允许虚假窄区间）。
    assert small_rule.radius >= large_rule.radius


def test_area_without_confirmed_refill_keeps_estimate_but_never_passes(session):
    # 需求 3：没有已确认补配量的区仍给预估（借用全场区间），但不能标记为校准通过。
    mapping = session.calibration
    other_areas = deice_AREA_NAMES[1:]
    pairs = []
    for area in other_areas:
        pairs += deice_synth_pairs(session, area, [(5., False)] * deice_LOCAL_SUPPORT)
    rules = deice_area_calibrations(pairs, mapping)
    empty_area = deice_AREA_NAMES[0]
    empty_rule = next(item for item in rules if item.area == empty_area)
    assert empty_rule.status == 'NO_LOCAL_EVIDENCE'
    assert empty_rule.local_samples == 0 and empty_rule.weight == 0.
    # 预估仍可给出：无本地证据时中心点不偏移，区间借用全场半径。
    assert empty_rule.apply(7.0) == 7.0
    low, high = empty_rule.band(7.0)
    assert high - low == pytest.approx(2 * empty_rule.radius)
    gates = deice_holdout_gates((), mapping, rules)
    lookup = deice_gate_lookup(rules, gates)
    assert lookup[empty_area]['eligible'] is False
    assert lookup[empty_area]['reasons'] == ('AREA_CALIBRATION_UNVERIFIED',)


def test_censored_and_unmatured_records_never_enter_area_calibration(session):
    # 需求 2：未确认（未成熟/截尾）的补配记录不能参与校准。
    mapping = session.calibration
    area = deice_AREA_NAMES[0]
    pairs = deice_synth_pairs(session, area, [(5., False)] * deice_LOCAL_SUPPORT
                              + [(99., True)] * 20 + [(99., False)])
    # 最后一条 target 已成熟但其余 99 均截尾；把它也改成无目标，模拟未成熟。
    pairs[-1] = (0.5, replace(pairs[-1][1], target=None))
    rules = deice_area_calibrations(pairs, mapping)
    rule = next(item for item in rules if item.area == area)
    assert rule.local_samples == deice_LOCAL_SUPPORT
    assert rule.status == 'LOCAL_VALIDATED'


def test_late_refill_records_cannot_reach_calibration(session):
    # 需求 2：校准截止后才确认的晚到补配记录，不能参与这次校准。
    from glycol_watch.glycol_ledger.service import deice_for_decision
    from glycol_watch.frost_curve.service import deice_signal_row
    from glycol_watch.refill_fit.service import deice_paired
    original = session.replay.calibration.booked
    target = next(row for row in original if row.area == deice_AREA_NAMES[0])
    # 同一修订版本的收件时间被推到校准截止之后，回放必须把它挡在校准窗之外。
    late = replace(target, received=session.clock.calibration_end + timedelta(hours=1))
    rows = tuple(late if row.reference == target.reference else row for row in session.source.rows)
    replay = deice_for_decision(rows, session.clock)
    assert target.reference not in replay.calibration.row_keys()
    assert (target.reference, 'LATE_DELIVERY') in replay.calibration.excluded
    cal_pairs = deice_paired(session.model, tuple(deice_signal_row(r) for r in replay.calibration.booked))
    rules = deice_area_calibrations(cal_pairs, session.calibration)
    late_area = next(item for item in rules if item.area == target.area)
    baseline_area = next(item for item in session.area_calibrations if item.area == target.area)
    assert late_area.local_samples == baseline_area.local_samples - 1


def test_repeated_upper_breach_pauses_area_even_when_global_coverage_passes(session):
    # 需求 4：某区反复超出区间上限，即使全场覆盖达标，该区也暂停自动排车。
    mapping = session.calibration
    rules = session.area_calibrations
    paused_area = deice_AREA_NAMES[0]
    anchor = next(row for row in session.audit if row.area == paused_area)
    # 构造留出窗：该区 4 笔远超上限，其余区内全部落在区间内。
    pairs = []
    for i in range(4):
        pairs.append((0.5, replace(anchor, reference=f'OVER-{i}', target=10_000.)))
    for area in deice_AREA_NAMES[1:]:
        other = next(row for row in session.audit if row.area == area)
        for i in range(10):
            low, high = mapping.band(0.5)
            pairs.append((0.5, replace(other, reference=f'OK-{area}-{i}',
                                       target=(low + high) / 2)))
    gates = deice_holdout_gates(pairs, mapping, rules)
    gate_by_area = {item.area: item for item in gates}
    assert gate_by_area[paused_area].paused is True
    assert gate_by_area[paused_area].over_upper == 4
    assert all(gate_by_area[area].paused is False for area in deice_AREA_NAMES[1:])
    lookup = deice_gate_lookup(rules, gates)
    assert 'AREA_HOLDOUT_BREACH' in lookup[paused_area]['reasons']
    assert lookup[paused_area]['eligible'] is False
    # 暂停只看本区：全场 30 笔中仅 4 笔越界，覆盖率约 87% 仍达标。
    total = sum(item.observed for item in gates)
    covered = sum(item.covered for item in gates)
    assert covered / total >= 0.8


def test_single_upper_breach_does_not_pause_area(session):
    # 红线需要“反复”越界，单笔超上限不应触发暂停。
    mapping = session.calibration
    area = deice_AREA_NAMES[0]
    anchor = next(row for row in session.audit if row.area == area)
    pairs = [(0.5, replace(anchor, reference='ONE-OVER', target=10_000.))]
    for i in range(9):
        low, high = mapping.band(0.5)
        pairs.append((0.5, replace(anchor, reference=f'IN-{i}', target=(low + high) / 2)))
    gates = deice_holdout_gates(pairs, mapping, session.area_calibrations)
    assert next(item for item in gates if item.area == area).paused is False


def deice_readings_for(session):
    def lookup(ticket):
        return session.live_signals[ticket.reference].source_values
    return lookup


def test_refine_moves_unverified_and_paused_area_candidates_to_manual(session):
    # 需求 1+3+4：候选单继承逐区区间；未通过校准或被暂停的区不能自动排车（带原因转人工）。
    candidates = session.candidates
    target_area = deice_AREA_NAMES[0]
    weak = deice_AreaCalibration(target_area, 3, 58, 3 / 11, 0.2, 2.0, 'LOW_LOCAL_SUPPORT')
    rules = tuple(weak if item.area == target_area else item for item in session.area_calibrations)
    gates = session.area_gates
    refined = deice_refine_candidates(
        candidates, session.replay.live, rules, gates, deice_readings_for(session))
    for candidate in refined:
        if candidate.area == target_area:
            assert 'AREA_CALIBRATION_UNVERIFIED' in candidate.reasons
            assert candidate.band[1] - candidate.band[0] == pytest.approx(2 * weak.radius)
        else:
            assert 'AREA_CALIBRATION_UNVERIFIED' not in candidate.reasons
    # 暂停区的单据同样被拦下，且预估仍然保留。
    paused_gate = replace(next(item for item in gates if item.area == target_area), paused=True)
    gate_tuple = tuple(paused_gate if item.area == target_area else item for item in gates)
    paused_refined = deice_refine_candidates(
        candidates, session.replay.live, rules, gate_tuple, deice_readings_for(session))
    flagged = [item for item in paused_refined if item.area == target_area]
    assert flagged and all('AREA_HOLDOUT_BREACH' in item.reasons for item in flagged)
    assert all(item.prediction > 0 for item in flagged)


def test_upstream_calibration_change_invalidates_old_preview(session, tmp_path):
    # 需求 6：上游校准结论变化后，旧试算指纹作废，不能再凭旧指纹签发。
    import json
    from glycol_watch.api import app, deice_from_disk
    from fastapi.testclient import TestClient
    import os
    os.environ['DECISION_LOG'] = str(tmp_path / 'decisions.db')
    client = TestClient(app)
    first = client.get('/api/plan').json()['report']
    old_fingerprint = first['fingerprint']
    # 用新的决策时钟重放（校准截止移动 → 校准结论与逐区区间随之变化）。
    later_clock = replace(session.clock,
                          calibration_end=session.clock.calibration_end + timedelta(hours=12),
                          scored=session.clock.scored + timedelta(hours=12))
    clock_path = tmp_path / 'clock.json'
    clock_path.write_text(json.dumps({
        'opened': later_clock.opened.isoformat(), 'fit_end': later_clock.fit_end.isoformat(),
        'calibration_end': later_clock.calibration_end.isoformat(),
        'scored': later_clock.scored.isoformat(), 'embargo_hours': later_clock.embargo_hours,
    }), encoding='utf-8')
    os.environ['BATCH_CLOCK'] = str(clock_path)
    app.dependency_overrides.clear()
    deice_from_disk.cache_clear()
    stale_issue = client.post('/api/issue', json={
        'capacity': first['scenario']['capacity'],
        'unavailable': first['scenario']['unavailable'],
        'fingerprint': old_fingerprint, 'key': 'stale-preview',
        'operator': '验收复核员', 'expected_revision': 0})
    assert stale_issue.status_code == 409
    current_report = client.get('/api/plan').json()['report']
    assert current_report['fingerprint'] != old_fingerprint
    del os.environ['BATCH_CLOCK']
    deice_from_disk.cache_clear()


def test_area_calibration_is_deterministic_and_complete(session):
    from glycol_watch.refill_fit.service import deice_paired
    rules_a = deice_area_calibrations(deice_paired(session.model, session.calibration_rows),
                                      session.calibration)
    rules_b = session.area_calibrations
    assert [item.public() for item in rules_a] == [item.public() for item in rules_b]
    assert {item.area for item in rules_a} == set(deice_AREA_NAMES)
    assert all(item.radius > 0 for item in rules_a)


def test_paused_area_never_gets_scheduled_in_plan(session):
    # 端到端：留出窗暂停的区，即使容量充足，其单据也只能转人工，不会自动排车。
    from dataclasses import replace as dc_replace
    from glycol_watch.tanker_load.service import deice_build_plan
    from glycol_watch.profile import deice_BASE_CAPACITY
    target_area = deice_AREA_NAMES[0]
    paused_gate = dc_replace(next(item for item in session.area_gates if item.area == target_area),
                             paused=True, over_upper=99)
    gates = tuple(paused_gate if item.area == target_area else item for item in session.area_gates)
    refined = deice_refine_candidates(
        session.candidates, session.replay.live, session.area_calibrations, gates,
        deice_readings_for(session))
    plan = deice_build_plan(refined, deice_BASE_CAPACITY)
    assert all(not (item.state == 'scheduled' and item.candidate.area == target_area)
               for item in plan.queue)
    paused_items = [item for item in plan.queue if item.candidate.area == target_area]
    assert paused_items and all(
        'AREA_HOLDOUT_BREACH' in item.candidate.reasons and item.state == 'manual'
        for item in paused_items)


def test_gate_thresholds_reject_invalid_arguments(session):
    with pytest.raises(ValueError, match='红线'):
        deice_holdout_gates((), session.calibration, session.area_calibrations, gate_count=0)
    with pytest.raises(ValueError, match='红线'):
        deice_holdout_gates((), session.calibration, session.area_calibrations, gate_count=True)
    with pytest.raises(ValueError, match='红线'):
        deice_holdout_gates((), session.calibration, session.area_calibrations, gate_rate=0.0)


def test_evidence_exposes_area_calibration_and_gates(session):
    evidence = session.evidence()
    assert {row['area'] for row in evidence['area_calibration']} == set(deice_AREA_NAMES)
    assert {row['area'] for row in evidence['area_holdout_gates']} == set(deice_AREA_NAMES)
    assert set(evidence['area_dispatch']) == set(deice_AREA_NAMES)
    # 晚到记录在回放审计中仍可查，但不进入任何分区的校准样本量。
    excluded = [(ref, reason) for window in evidence['replay']['windows']
                for row in window['excluded'] for ref, reason in [(row['reference'], row['reason'])]]
    assert ('GLY-00013', 'LATE_DELIVERY') in excluded
    assert sum(row['local_samples'] for row in evidence['area_calibration']) \
        == session.calibration.count


def test_classification_bands_never_leave_unit_interval():
    # 分类模式下逐区区间与全局校准契约一致，必须收敛在 [0, 1]。
    from glycol_watch.mix_validation.calibration import deice_calibrate

    class Row:
        def __init__(self, area, ref, target):
            self.area, self.reference, self.target, self.censored = area, ref, target, False

    pairs = [(0.7, Row(deice_AREA_NAMES[i % 3], f'C-{i}', float(i % 2))) for i in range(40)]
    mapping = deice_calibrate(pairs, True)
    rules = deice_area_calibrations(pairs, mapping)
    assert all(item.classification for item in rules)
    for rule in rules:
        for forecast in (0.05, 0.5, 0.95):
            low, high = rule.band(mapping.apply(forecast))
            assert 0.0 <= low <= high <= 1.0
            assert 0.0 <= rule.apply(mapping.apply(forecast)) <= 1.0
