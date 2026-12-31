"""一客逍游·逸兴的纯键盘出招判定。每次判定只使用新画面，不预排整套连招。"""
from dataclasses import dataclass


@dataclass
class PeregrineRotation:
    cost: int
    capacity: int | None = None
    hp: float | None = None
    observed_at: float = -1000.
    danger_until: float = -1000.
    weapon_at: float = -1000.
    dodge_at: float = -1000.
    ultimate_at: float = -1000.
    branch_at: float = -1000.

    def can_cast(self, hud):
        # 上限来自本层的能量 OCR。漏读时只在接近满条、图标确实亮起时尝试。
        required = self.cost / self.capacity if self.capacity else .95
        return hud.ultimate and hud.sp >= required

    def choose(self, hud, now):
        if self.hp is not None and now - self.observed_at < 3 and self.hp - hud.hp >= .05:
            self.danger_until = now + 1.0
        self.observed_at, self.hp = now, hud.hp
        hurt = now < self.danger_until
        danger = hurt or hud.hp <= .45
        since_u, since_k = now - self.weapon_at, now - self.dodge_at

        # 剑势是血条上方的四格，与 SP 独立。优先分支，不用必杀或短按打断。
        if hud.sword_stacks == 4:
            if hud.attack and now - self.branch_at >= 1.8:
                return "branch", "sword_full"
            if hurt and hud.dodge and since_k >= .60:
                return "dodge", "hit"
            return None, "wait_branch"

        # 主要靠武器和分支输出。稳定时只在能量接近满条且上一轮已用过武器时插入必杀。
        if (self.can_cast(hud) and now - self.ultimate_at >= (7. if danger else 14.)
                and (danger or (hud.sp >= .90 and self.weapon_at > self.ultimate_at))):
            if not danger and since_u < .40:
                return None, "wait_weapon"
            return "ultimate", "danger" if danger else "energy"

        # 普通闪避图标亮起并不代表极限闪避已转好。受击时允许用普通闪避避险。
        can_dodge = hud.dodge and since_k >= (.48 if danger else .58)
        if can_dodge and danger and (hurt or since_k >= 1.2):
            return "dodge", "hit" if hurt else "low_hp"
        # 逸兴使武器技和极限闪避互相刷新。U 刚用完转暗，或 K 出现金边时才尝试接续。
        if can_dodge and not hud.weapon and (hud.dodge_ready or (since_u < .85 and since_u < since_k)):
            return "dodge", "refresh_weapon"
        if hud.weapon and since_u >= .20:
            return "weapon", "weapon_ready"
        if can_dodge and not hud.weapon and since_k >= 1.25:
            return "dodge", "reposition"
        return None, "wait"

    def sent(self, action, now):
        if action == "weapon":
            self.weapon_at = now
        elif action == "dodge":
            self.dodge_at = now
            self.danger_until = -1000.
        elif action == "ultimate":
            self.ultimate_at = now
            self.danger_until = -1000.
        elif action == "branch":
            self.branch_at = now
            self.danger_until = -1000.
