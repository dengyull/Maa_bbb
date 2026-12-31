"""乐土入口和领奖恢复。识别到新的页面前始终留在原任务的分流节点。"""


ENTRY = "往世乐土-入口分流"
START = "启动并进入游戏"
CAP = "往世乐土-打完领奖-乐土币刷满了"
SIGN_IN = "舰桥-跨日签到页"
DISMISS = "乐土币-跨日签到返回"
SIGN_WAIT = "乐土入口-等待签到关闭按钮"
SIGN_BLOCK = "乐土入口-签到仍遮挡"
SIGN_ROUTES = ("[JumpBack]" + DISMISS, "[JumpBack]" + SIGN_WAIT, SIGN_BLOCK)
NETWORK = "乐土入口-网络重试"
AD_CLOSE = "乐土入口-关闭活动广告"
AD_WAIT = "舰桥-等待广告关闭按钮"
AD_BLOCK = "乐土入口-活动遮挡"
AD_ROUTES = ("[JumpBack]" + AD_CLOSE, "[JumpBack]" + AD_WAIT, AD_BLOCK)

# JumpBack 命中后会重新开始父节点的识别计时，父节点的 timeout 无法约束连续命中。
# 只在本次乐土上下文中限次，公共的加载和弹窗节点仍供其他任务使用。
ROUND_LIMITS = {
    "往世乐土-打开快速出击": 5, "往世乐土-点击选择深层序列": 5,
    "往世乐土-点击普通战斗": 3, "乐土刷级-通用-关卡效果变化": 3,
    "往世乐土-战斗-对话ing": 5, "往世乐土-等爱莉说话": 5, "通用-加载中": 45,
    "往世乐土-未选择任何增益": 2,
    "往世乐土-增益选择-尝试滑动至最上方": 6, "往世乐土-增益选择-尝试滑动至最下方": 6,
    **{f"往世乐土-增益选择-{part}-实际选择-未选中": 3 for part in
       ("上半-换怪", "上半-第二条", "上半-第三条", "下半-第四条", "下半-第五条", "下半-第六条", "下半-第七条")},
}
ROUND_RESETS = (*ROUND_LIMITS, "往世乐土-点击减负战斗", "往世乐土-点击减负战斗-文字",
                "往世乐土-打完领奖-领完奖点返回", CAP)


def guard_bridge(routes):
    """签到和广告都可能透出舰桥图标。只在前景消失后检查大厅或舰桥。"""
    names = ("成功进入游戏主菜单", "乐土币-从舰桥返回", "乐土币-回到大厅")
    if any(_name(item) in names for item in routes):
        # 同一份资源可反复切换运行目标，不能累计旧的关闭或等待节点。
        prompts = (SIGN_IN, DISMISS, SIGN_WAIT, SIGN_BLOCK, AD_CLOSE, AD_WAIT, AD_BLOCK)
        routes = [item for item in routes if _name(item) not in prompts]
        i = next(i for i, item in enumerate(routes) if _name(item) in names)
        routes[i:i] = SIGN_ROUTES + AD_ROUTES
    return routes


def failure_action():
    # StopTask 在当前 Maa 版本中会把保护性停止报告为成功。
    return {"type": "Custom", "param": {
        "custom_action": "ElysianConfigure", "custom_action_param": {"failure": True}}}


def _name(item):
    return item["name"] if isinstance(item, dict) else item.removeprefix("[JumpBack]")


def _startup(context, patch):
    """仅复用能识别出具体页面的登录动作。每次动作后都重新检查乐土画面。"""
    routes = ["[JumpBack]乐土入口-等待转场"]
    for name in ("点击任意位置进入游戏", "进入游戏-月卡领取-15天奖励", "启动游戏-领取月卡",
                 "模拟器包名游戏启动"):
        node = context.get_node_data(name) or {}
        if not node.get("enabled", True) or not node.get("action") or node.get("next"):
            continue
        launch = name == "模拟器包名游戏启动"
        if launch:
            if node["action"]["type"] != "StartApp":
                continue
        elif node["recognition"]["type"] == "DirectHit":
            continue
        # 只给乐土内的副本限次，保留桌面端的长按、不同安卓包名和繁中识别。
        key = "乐土入口-" + name
        patch[key] = {
            "recognition": node["recognition"], "action": node["action"],
            "max_hit": 1 if launch else 3, "post_delay": max(800, node.get("post_delay", 0)),
        }
        routes.append("[JumpBack]" + key)
    return routes


def apply_fallbacks(context, patch, goal):
    """在最后提交本次任务前调用。试跑、仅接管、已有局恢复不能因超时重开。"""
    # 该弹窗与刷级工具共享，只在周常上下文中改变失败语义。
    patch["乐土战前-关卡效果变化未关闭"] = {"action": failure_action()}
    for name, limit in {**ROUND_LIMITS, "往世乐土-点击出击的挑战": 5, "往世乐土-点击进入往世乐土": 5,
                        "点击空白位置关闭": 3, "往世乐土-继续未完成的挑战": 1}.items():
        patch.setdefault(name, {})["max_hit"] = limit
    # 顶栏按钮未确认时，禁止补点出击。仅在重新读到目标周掉落后才重置单局次数。
    for name in ("往世乐土-总任务层", "往世乐土-已进入往世乐土"):
        patch.setdefault(name, {}).update(timeout=30000, on_error=["乐土关内-失败停止"])
    entry = patch.get(ENTRY, {})
    routes = entry.get("next", [])
    if any(_name(item) == START for item in routes):
        # 公共启动链中的 ESC 和空任务会在首帧黑屏时占住后续所有帧。
        # 删除这一跳，让入口超时约束未知画面的等待阶段。
        prompts = (NETWORK, CAP, DISMISS, AD_CLOSE, AD_WAIT, AD_BLOCK)
        routes = [item for item in routes if _name(item) not in (START, *prompts)]
        before = next((i for i, item in enumerate(routes)
                       if _name(item).startswith("往世乐土-打完领奖-")
                       or _name(item) in ("往世乐土-总任务层", "乐土币-检查掉落", "乐土目标-回领奖大厅")), len(routes))
        routes[before:before] = ["[JumpBack]" + n for n in prompts if n != AD_BLOCK] + [AD_BLOCK]
        entry["next"] = routes + _startup(context, patch)
    # 只借用公共签到页的识别。关闭按钮晚出现时等新帧，禁止点击「领取」或把遮挡当成已返回。
    signin = {"type": "Or", "param": {"any_of": [SIGN_IN]}}
    patch[SIGN_WAIT] = {"recognition": signin, "action": "DoNothing", "max_hit": 3,
                        "pre_delay": 0, "post_delay": 550}
    patch[SIGN_BLOCK] = {"recognition": signin, "action": failure_action(),
                         "focus": {"Node.Action.Starting": "签到仍遮挡舰桥，未确认返回"}}
    for name, override in patch.items():
        if not name.startswith("往世乐土-打完领奖-") or "next" not in override:
            continue
        if goal == "both":
            # 领奖后透出的大厅也会被 OCR 命中，先消除前景再决定从大厅还是舰桥查币。
            override["next"].sort(key=lambda item: _name(item) not in (NETWORK, CAP))
        override["next"] = guard_bridge(override["next"])
    done = "乐土币-已满"
    patch[done] = {"next": guard_bridge(context.get_node_data(done)["next"])}
