from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class deice_AreaCalibration:
    """逐区补醇量区间。

    中心点与半径均以“全局校准后的预测量”为坐标，应用时叠加到全局校准结论上。
    ``status`` 只描述本区校准是否通过；未通过的区仍给出可展示的预估区间，
    但该区间不能作为自动排车依据。
    """
    area: str
    local_samples: int
    pooled_samples: int
    weight: float
    offset: float
    radius: float
    status: str
    classification: bool = False

    def apply(self, adjusted_forecast):
        if self.status == 'NO_LOCAL_EVIDENCE':
            value = adjusted_forecast
        else:
            value = adjusted_forecast + self.offset
        if self.classification:
            return min(1., max(0., value))
        return max(0., value)

    def band(self, adjusted_forecast):
        center = self.apply(adjusted_forecast)
        low = max(0., center - self.radius)
        high = min(1., center + self.radius) if self.classification else center + self.radius
        return low, high

    def public(self):
        return {'area': self.area, 'status': self.status, 'local_samples': self.local_samples,
                'pooled_samples': self.pooled_samples, 'shrink_weight': round(self.weight, 6),
                'offset': round(self.offset, 6), 'radius': round(self.radius, 6)}


@dataclass(frozen=True, slots=True)
class deice_HoldoutGate:
    """留出窗逐区复核结论。反复超出区间上限的区即使全场覆盖达标也暂停自动排车。"""
    area: str
    observed: int
    covered: int
    over_upper: int
    under_lower: int
    upper_rate: float
    paused: bool
    breaches: tuple[dict, ...]

    def public(self):
        return {'area': self.area, 'observed': self.observed, 'covered': self.covered,
                'over_upper': self.over_upper, 'under_lower': self.under_lower,
                'upper_breach_rate': round(self.upper_rate, 6), 'auto_dispatch_paused': self.paused,
                'breaches': list(self.breaches)}
