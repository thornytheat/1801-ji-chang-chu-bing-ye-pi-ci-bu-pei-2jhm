from collections import defaultdict
from math import isfinite, sqrt
from statistics import median
from .contracts import deice_AreaCalibration, deice_HoldoutGate
from ..mix_validation.calibration import deice_residual_radius
from ..profile import deice_AREA_NAMES

# 本区至少要有多少笔已确认补配量，才允许把该区校准标记为通过。
deice_LOCAL_SUPPORT = 8
# 收缩先验强度：达到该样本量时，本区结论与全局结论各占约一半权重。
deice_PRIOR_STRENGTH = 8.0
# 留出窗暂停自动排车的两条并行红线（同时判定，满足其一即暂停）。
deice_GATE_COUNT = 3
deice_GATE_RATE = 0.20


def deice_observed(pairs, mapping):
    """只保留在校准截止前已确认（成熟且未截尾）的补配记录，返回全局校准坐标下的残差。"""
    grouped = defaultdict(list)
    for raw, row in pairs:
        if row.target is None or row.censored:
            continue
        adjusted = mapping.apply(raw)
        grouped[row.area].append((row.reference, adjusted, row.target, row.target - adjusted))
    return grouped


def deice_area_calibrations(pairs, mapping):
    """分层收缩校准：小分区向全场区间收缩，样本充足的区保留局部长期偏差。

    收缩权重 w = n / (n + K)：n 很小的区几乎沿用全场区间，避免几笔误差带动区间跳动；
    n 越大越接近独立分区校准，局部长期少估不会被全场平均掩盖。
    区间半径在收缩的同时按 1/sqrt(n) 膨胀，薄样本不会得到虚假的窄区间。
    """
    classification = mapping.classification
    grouped = deice_observed(pairs, mapping)
    global_residuals = [residual for bucket in grouped.values() for _, _, _, residual in bucket]
    global_radius = deice_residual_radius(global_residuals)
    total = len(global_residuals)
    results = []
    for area in deice_AREA_NAMES:
        bucket = grouped.get(area, ())
        n = len(bucket)
        if n == 0:
            # 没有任何已确认补配量：仍借用全场区间给出预估，但不得标记为校准通过。
            results.append(deice_AreaCalibration(area, 0, total, 0.0, 0.0, global_radius,
                                                 'NO_LOCAL_EVIDENCE', classification))
            continue
        local_residuals = [residual for _, _, _, residual in bucket]
        local_bias = float(median(local_residuals))
        weight = n / (n + deice_PRIOR_STRENGTH)
        offset = weight * local_bias
        local_radius = deice_residual_radius([residual - local_bias for residual in local_residuals])
        pooled_radius = weight * local_radius + (1.0 - weight) * global_radius
        inflation = 1.0 + 1.0 / sqrt(n)
        radius = float(pooled_radius * inflation)
        if not all(isfinite(value) for value in (offset, radius)) or radius < 0:
            raise ValueError('分区校准产生非法区间')
        status = 'LOCAL_VALIDATED' if n >= deice_LOCAL_SUPPORT else 'LOW_LOCAL_SUPPORT'
        results.append(deice_AreaCalibration(area, n, total, float(weight), offset, radius,
                                             status, classification))
    return tuple(results)


def deice_holdout_gates(pairs, mapping, areas, *, gate_count=deice_GATE_COUNT, gate_rate=deice_GATE_RATE):
    """留出窗复核：逐区统计超出本区区间上/下限的笔数，反复超上限即暂停自动排车。

    判定只看本区表现，与全场覆盖率无关；这是对“全场覆盖达标但局部失控”的硬拦截。
    """
    if not isinstance(gate_count, int) or isinstance(gate_count, bool) or gate_count < 2:
        raise ValueError('暂停红线笔数须为不小于 2 的整数')
    if not isfinite(gate_rate) or not 0.0 < gate_rate <= 1.0:
        raise ValueError('暂停红线比例须为 (0, 1] 内的有限数')
    calibrations = {item.area: item for item in areas}
    grouped = deice_observed(pairs, mapping)
    results = []
    for area in deice_AREA_NAMES:
        bucket = grouped.get(area, ())
        low_hits = high_hits = covered = 0
        breaches = []
        for reference, adjusted, target, _ in bucket:
            rule = calibrations[area]
            low, high = rule.band(adjusted)
            if target > high:
                high_hits += 1
                breaches.append({'reference': reference, 'target': round(float(target), 6),
                                 'upper': round(float(high), 6), 'direction': 'OVER_UPPER'})
            elif target < low:
                low_hits += 1
            else:
                covered += 1
        n = len(bucket)
        upper_rate = high_hits / n if n else 0.0
        paused = n > 0 and (high_hits >= gate_count or (high_hits >= 2 and upper_rate > gate_rate))
        results.append(deice_HoldoutGate(area, n, covered, high_hits, low_hits, upper_rate,
                                         paused, tuple(breaches)))
    return tuple(results)


def deice_gate_lookup(areas, gates):
    """汇总每个区的自动排车资格及原因代码。"""
    calibration_by_area = {item.area: item for item in areas}
    gate_by_area = {item.area: item for item in gates}
    lookup = {}
    for area in deice_AREA_NAMES:
        rule = calibration_by_area[area]
        gate = gate_by_area[area]
        reasons = []
        if rule.status != 'LOCAL_VALIDATED':
            reasons.append('AREA_CALIBRATION_UNVERIFIED')
        if gate.paused:
            reasons.append('AREA_HOLDOUT_BREACH')
        lookup[area] = {'eligible': not reasons, 'reasons': tuple(reasons),
                        'calibration_status': rule.status, 'over_upper': gate.over_upper,
                        'upper_breach_rate': gate.upper_rate}
    return lookup


def deice_refine_candidates(candidates, tickets, areas, gates, readings_for):
    """把逐区校准结论套用到待办候选单，并据留出窗闸门追加人工复核原因。

    预测量与区间改用本区收缩后的结论（局部长期少估在此被修正）；
    未通过本区校准或被留出窗暂停的区，其单据保留预估但强制转人工，不能自动排车。
    候选单的排车阈值（cutoff）仍沿用全局校准结论，避免分区样本直接改写行动线。
    """
    from dataclasses import replace
    from math import ceil
    from ..tanker_load.rules import deice_demand_and_limits
    calibration_by_area = {item.area: item for item in areas}
    gates_by_area = deice_gate_lookup(areas, gates)
    ticket_by_ref = {ticket.reference: ticket for ticket in tickets}
    refined = []
    for candidate in candidates:
        ticket = ticket_by_ref[candidate.reference]
        rule = calibration_by_area[candidate.area]
        prediction = rule.apply(candidate.prediction)
        band = tuple(round(value, 6) for value in rule.band(candidate.prediction))
        request, deadline, _cutoff, priority, _hard_reasons = deice_demand_and_limits(
            readings_for(ticket), prediction, band)
        reasons = tuple(candidate.reasons) + gates_by_area[candidate.area]['reasons']
        refined.append(replace(candidate, prediction=round(prediction, 6), band=band,
                               request=max(1, ceil(request)), priority=round(priority, 8),
                               reasons=reasons, deadline=deadline))
    return tuple(refined)
