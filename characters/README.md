# 角色出招表

[乐土装甲速查](乐土适配.md) 列出了各套装甲的战斗条件、专属刻印、体系门、推荐核心与攻略链接。游戏装甲名对应 `character`，增幅后的名称可列在 `profile.aliases`。

每个 JSON 文件描述一个角色的一个乐土流派。文件名可以自定义，但必须放在本目录并使用 `.json` 后缀。

最小结构如下：

```json
{
  "character": "角色名",
  "variant": "流派标识",
  "profile": {
    "requires_signet": "核心刻印名",
    "opening": ["support_1", "support_2"],
    "cycle": ["weapon"],
    "interval_ms": 120,
    "support_interval_s": 30
  },
  "touch_actions": {
    "weapon": [1045, 512]
  }
}
```

`entry` 在每层第一次战斗时执行一次，`opening` 按助战间隔重复，`cycle` 为主循环。拿到专属后可在 `cycle_by_signet` 中按刻印短名切换循环，按配置顺序取第一个匹配项。新增配置后，在 `assets/tasks/周常/往世乐土.json` 的角色和流派下拉框中注册对应的 `character` 和 `variant`。

常用动作包括 `attack`、`weapon`、`support_1`、`support_2`、`elysian_support`、`ultimate`、`star_ring`、`dodge`、`jump` 和 `movement`。分支长按 `branch`、长按武器 `hold_weapon`、长按必杀 `hold_ultimate` 的持续时间分别由 `branch_hold_ms`、`hold_weapon_ms`、`hold_ultimate_ms` 设置。`action_delay_ms` 可按动作名指定释放后的等待毫秒数，未单独设置时使用 `interval_ms`。

可选字段 `hold_attack`（布尔，默认 `false`）：为 `true` 时战斗中**全程按住普攻**——开始战斗时按下、战斗结束/停止/异常时自动松开；按住期间不执行 `attack` 点按，也不触发 `branch`（两者共用普攻按钮，互斥）。按下与松开分别使用资源包节点 `按下攻击_action` / `松开攻击_action`，安卓端为触摸、桌面端为按键。
