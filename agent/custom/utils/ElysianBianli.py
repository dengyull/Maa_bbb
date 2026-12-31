"""时序之律者纯键盘必杀。仅在下一个战斗输入前核对这一组 I 的结果。"""
from dataclasses import dataclass
import json

from .ElysianHeliaHud import keyboard_bar_masks, bar_length


def energy(image):
    bars = keyboard_bar_masks(image)
    if bars is None:
        return None
    mask = bars[1]
    length = bar_length(mask)
    # 「+15」「+150」比普通的回能提示宽，会把 187/187 的满条截成 46% 或 44%。
    # 只补满条中央的文字缺口。缺口内要有残余实条，右侧须连续亮到末端。
    if 204 <= length < 224:
        filled = mask.sum(axis=0) >= 2
        if filled[length + 1:length + 21].sum() >= 8 and filled[280:478].all():
            length = 480
    return round(length / 480, 4)


@dataclass
class BianliCast:
    key: tuple
    floor: int
    started: float
    before: float | None
    attempt: int = 1

    def log(self, event, reason="", samples=()):
        row = dict(id=f"{self.floor}-{self.started:.6f}", floor=self.floor, event=event,
                   attempt=self.attempt, before=self.before, reason=reason,
                   samples=[dict(sp=sp, lit=bool(lit), ready=bool(ready)) for sp, lit, ready in samples])
        print("BianliCast " + json.dumps(row, ensure_ascii=False), flush=True)

    def assess(self, samples, elapsed):
        """0.46/1.00 来回波动是能量条被遮挡的一种表现，亮键也可能在收招。"""
        if elapsed > 10 or self.before is None or len(samples) != 2:
            return "unknown"
        if any(sp is None for sp, _, _ in samples):
            return "unknown"
        if all(not lit and self.before - sp >= .18 for sp, lit, _ in samples):
            return "confirmed"
        # 首按后仅允许在连续两帧仍可输入、能量未明显变化时补一次。
        if (self.attempt == 1 and elapsed <= 1.5 and self.before > 0
                and all(ready and abs(self.before - sp) <= .08 for sp, _, ready in samples)):
            return "retry"
        return "unknown"
