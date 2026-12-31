"""关内前景拦截和页面重试预算。不以按键成功或倒计时变化代替切页。"""
from dataclasses import dataclass, field
import re
import time

from .ElysianPolicy import compare_key, normalize, read_floor, read_score, signet_detail_open, signet_key


_NETWORK = re.compile(
    r"(?:网络|網絡|網路)(?:连接|連接|連線)?(?:失败|失敗|异常|異常|错误|錯誤|超时|超時|中断|中斷|断开|斷開|不稳定|不穩定)"
    r"|(?:与服务器的?|與伺服器的?)?(?:连接|連接|連線)(?:已)?(?:中断|中斷|断开|斷開|超时|超時)"
    r"|(?:正在|尝试|嘗試)(?:重连|重連|重新连接|重新連線)"
)
_RETRY = r"重试|重試|重新连接|重新連線|重新連接|重连|重連|再次尝试|重新尝试"
_NETWORK_LIMIT = 75
_PAGE_LIMIT = 30
_ATTEMPT_LIMIT = 600
# 仅在重连导航中统一菜单用字。网络重试、战斗与刻印仍用原始识别文本。
_MENU = str.maketrans("擊補給戰樂記憶場萬虛層當進結繼續開隊確認領獎積棄簽鬥",
                      "击补给战乐记忆场万虚层当进结继续开队确认领奖积弃签斗")


def network_prompt(text):
    return bool(_NETWORK.search(text))


def _button(rows, pattern, left, top, right, bottom):
    points = []
    for row in rows:
        x, y, w, h = row["box"]
        cx, cy = x + w/2, y + h/2
        if left <= cx <= right and top <= cy <= bottom and re.fullmatch(pattern, normalize(row["text"])):
            points.append((cx, cy))
    return points[0] if len(points) == 1 else None


@dataclass
class _Connection:
    since: float
    last: tuple | None = None
    tries: int = 0
    retry_at: float = 0
    visits: dict[str, int] = field(default_factory=dict)
    visit_at: float = 0
    ads: int = 0
    ad_retry_at: float = 0

    def stable(self, key):
        previous, self.last = self.last, key
        return bool(key and previous == key)


@dataclass
class _Recovery:
    floor: int
    reconnect: _Connection | None = None
    outages: int = 0
    page: str = ""
    since: float = 0
    allow_at: float = 0
    attempts: int = 0
    saved_pause: bool = False


def elysian_story_content(rows):
    """顶栏属于通用剧情控件。接管时再核对说话人位置或乐土专用提示。"""
    for row in rows:
        x, y, _, _ = row["box"]
        text = compare_key(row["text"])
        if 300 <= x <= 450 and 500 <= y <= 550:
            # 千劫的名字会被读成干劫；维尔薇的名字前还可能带人格称谓。
            if text in ("爱莉希雅", "凯文", "伊甸", "阿波尼亚", "千劫", "干劫", "苏", "樱",
                        "科斯魔", "梅比乌斯", "格蕾修", "华", "帕朵菲莉丝") or text.endswith("维尔薇"):
                return True
        if 175 <= x <= 260 and 550 <= y <= 605 and text.startswith(
                ("欢迎来到菲莉丝的商店", "限时挑战成功", "已获得三个来自同一")):
            return True
    return False


def _bridge_ad(run, link, now):
    # 遮罩下的出击、挑战文字仍能被 OCR 读到。没有独立的关闭框就保持等待，
    # 既不点击海报也不让画面闪烁重置 75 秒恢复预算。
    close = run.hit("舰桥-关闭活动广告")
    point = None
    if close:
        x, y, w, h = close.box
        if 1160 <= x+w/2 < 1280 and 0 <= y+h/2 < 100:
            point = (x+w/2, y+h/2)
    if (link.stable(("广告", point) if point else None)
            and link.ads < 3 and now >= link.ad_retry_at):
        link.ads += 1
        link.ad_retry_at = now + 3
        link.last = None
        run.phase("关闭舰桥活动广告", f"第 {link.ads}/3 次，随后重新核对出击入口")
        run.click(*point, .8, hold=.15)


def _bridge_text(run):
    # 大幅海报会盖住「女武神」，但还能读到「补给」和底图上的「出击」。
    return any(s in run.text for s in ("女武神", "补给", "補給")) and _button(
        run.items, "出[击擊]", 1050, 230, 1280, 490)


def _bridge_target(run, kind, node):
    match = run.hit(node)
    if match:
        x, y, w, h = match.box
        return kind, (x+w/2, y+h/2)
    return None


def _restored_page(run):
    """重连动画、只有血量的残帧以及其他挑战的楼层都不能解除输入拦截。"""
    text = run.text.translate(_MENU)
    if any(s in text for s in ("账号", "登录", "切换账户", "登錄", "登入", "帳號", "身份验证",
                               "实名认证", "开始战斗", "确定队伍", "重新登录", "每日签到")):
        return None
    if "是否放弃" in text:
        return ("放弃确认",)
    if "点击空白处关闭界面" in text or ("锈蚀之徽" in text and "上限" in text):
        return ("成绩或奖励",)
    if "重新挑战本层" in text or ("挑战得分" in text and "直接结算" in text):
        return ("战败",)
    if "当前挑战进度" in text or "直接结算" in text or "继续挑战" in text:
        resume = _button(run.items, "[继繼][续續]挑[战戰]", 630, 420, 1280, 720)
        if "当前挑战进度" in text and resume and _button(run.items, "直接[结結]算", 0, 420, 1280, 720):
            return "挑战进度", resume
        return None
    if "命定的歧路" in text and "深层序列" in text:
        return ("大厅",)
    # 推荐页和挑战页都能读到「往世乐土」与「记忆战场」。与外层使用同一套
    # 模板、亮度和双标签判定，只点本帧的匹配框，不在整屏文字里另找同名按钮。
    if _bridge_text(run):
        return _bridge_target(run, "舰桥", "点击主菜单处的出击")
    if "往世乐土" in text and ("记忆战场" in text or "万象虚境" in text):
        target = _bridge_target(run, "挑战列表", "往世乐土-点击进入往世乐土")
        if target:
            return target
    if "出击" in text and "挑战" in text:
        return _bridge_target(run, "出击", "乐土入口-出击页")
    if all(s in text for s in ("战况报告", "状态列表", "往世乐土")):
        return ("暂停",)
    if "跳过剧情" in text or run.story_page():
        return ("剧情",) if elysian_story_content(run.items) else None
    if run.in_shop() or run.signet_page() or "请选择下一层" in text:
        return ("商店或刻印",)
    if "战斗失败" in text and "超时" not in text:
        return ("战败",)
    floor = read_floor(run.items)
    if floor and floor[1] in (17, 18) and (not run.state.floor or floor[0] in (
            run.state.floor, run.state.floor + 1)):
        if "抵达层数" in text or run.arena():
            return ("关内", floor)
    if "抵达层数-减负层" in text and run.state.floor <= 7:
        return ("减负",)
    return None


def _connection(run, guard, now, halt):
    text = run.text
    error = network_prompt(text)
    home = _bridge_text(run)
    ad_hint = home or re.search(r"[点點][击擊](?:前往|空白)", text)
    ad = not error and ad_hint and run.hit("舰桥-活动广告遮挡")
    link = guard.reconnect
    if link is None:
        if not (error or home or ad):
            return False
        # phase 会先松开所有长按键。解除后仍沿用本层已有预算。
        if error:
            run.phase("等待网络恢复", "拦截网络弹窗，等待独立重试按钮")
        else:
            run.phase("意外返回舰桥", "重新核对原挑战，不另开新局")
        guard.outages += 1
        if guard.outages > 3:
            raise halt("同层反复断线或返回舰桥，保留本局进度")
        link = guard.reconnect = _Connection(now)
        run.floor_candidate = run.retry.hud = None
    if now - link.since >= _NETWORK_LIMIT:
        raise halt("网络恢复超时，未确认原挑战画面，保留进度")
    text = text.translate(_MENU)
    button = _button(run.items, _RETRY, 275, 390, 1005, 585)
    if error or button:
        # 连续两帧确认中部网络提示和唯一同位置按钮。绝不使用通用“确定”或固定坐标。
        title = any(network_prompt(normalize(i["text"])) and 300 <= x+w/2 <= 980 and 95 <= y+h/2 <= 395
                    for i in run.items for x, y, w, h in [i["box"]])
        prev = link.last
        link.last = ("重连", button) if title and button else None
        if (link.last and prev and prev[0] == "重连" and link.tries < 3 and now >= link.retry_at
                and max(abs(a-b) for a, b in zip(button, prev[1])) <= 10
                and not any(w in text for w in ("是否放弃", "直接结算", "重新挑战本层"))):
            link.tries += 1
            link.retry_at = now + 3 * link.tries
            link.last = None
            run.phase("网络重连", f"第 {link.tries}/3 次")
            run.click(*button, .8, hold=.15)
        return True

    if ad:
        if run.state.trial or any(s in text for s in ("账号", "帳號", "登录", "登入", "是否放弃", "直接结算", "确定队伍")):
            link.last = None
            return True
        _bridge_ad(run, link, now)
        return True
    page = _restored_page(run)
    # OCR 边框可有几像素抖动，连续核对页面，点击采用第二帧的位置。关内仍须同一楼层。
    if not link.stable(page[:1] if page and page[0] in ("出击", "舰桥", "挑战列表") else page):
        return True
    kind = page[0]
    settling = run.settlement_requested or getattr(run, "pending_settlement", None)
    if kind in ("舰桥", "出击", "挑战列表", "大厅", "挑战进度") and not settling:
        # 只走已确认的旧局入口。返回后仍在重连状态，房间和按钮都要连续两次出现。
        if (run.state.trial or not run.state.floor or run.final_clear
                or any(s in text for s in ("挑战积分", "挑战结束", "挑战成功", "领取奖励", "取消", "确认"))):
            raise halt("重连后无法确认原挑战，已保留进度")
        if kind not in link.visits:
            link.visit_at = now
        if link.visits.get(kind, 0) >= 2 or now < link.visit_at:
            return True
        if kind == "大厅":
            deep = _button(run.items, "深[层層]序列", 1000, 15, 1280, 180)
            if not deep:
                return True
            run.phase("重连返回大厅", "查找原进度，不另开战斗")
            run.click(*deep, 1)
        else:
            run.phase("重连返回" + kind)
            run.click(*page[1], 1)
        link.visits[kind] = link.visits.get(kind, 0) + 1
        link.visit_at = now + 6
        link.last = None
        return True

    if link.visits and not settling:
        # 已离开关内，需要重新实读装甲和必需专属。原有商店、已获刻印和战败次数保留。
        run.state.role_verified = run.state.build_verified = False
        required = signet_key(run.required_signet())
        run.state.acquired[:] = [s for s in run.state.acquired if signet_key(s) != required]
        run.build_signature, run.build_scrolls = "", 0
        run.enter_pending = run.gate_recovery_phase = None
        if run.retry.started is not None and "挑战进度" in link.visits:
            run.retry.requested = True
    # 断线时间不占用战斗、传送或同层重试的超时，次数和已发起的购买保持不变。
    elapsed = now - link.since
    for name in ("floor_since", "progress_at", "nav_started", "enter_at", "gate_recovery_at"):
        if getattr(run, name, 0):
            setattr(run, name, getattr(run, name) + elapsed)
    if run.retry.started is not None:
        run.retry.started += elapsed
    guard.since += elapsed
    guard.reconnect = None
    run.phase("网络恢复", f"已连续两帧核对{page[0]}，继续当前任务")
    return False


def _screen(run):
    text = run.text
    if "是否放弃并结算" in text:
        return "确认结算"
    if "锈蚀之徽" in text and "上限" in text:
        return "关闭掉落提示"
    if "跳过剧情" in text and "确认" in text:
        return "跳过剧情确认"
    if "继续挑战" in text and "直接结算" in text:
        return "继续挑战"
    if "点击空白处关闭界面" in text:
        if not run.settlement_requested or getattr(run, "settlement_result_seen", False):
            return "关闭成绩"
        return ""  # 成绩动画按原来三帧复核，不能抑制新出现的正确分数
    if "战斗失败" in text and getattr(run, "settlement_requested", False):
        return "退出动画"
    if "状态列表" in text and "战况报告" in text and "往世乐土" in text:
        if getattr(run, "final_exit", False):
            return "暂停结算"
        if not run.state.role_verified:
            return "暂停核对角色"
        if not run.state.build_verified or run.resume_identity:
            return "暂停核对刻印"
        return "继续战斗"
    if run.state.floor and (run.shop_done or not run.state.shop_enabled) and run.in_shop():
        return "商店返回"
    if (getattr(run, "final_exit", False) and not run.settlement_requested
            and read_floor(run.items) in ((18, 18), (18, 17))):
        return "打开英桀房暂停"
    if "当前层数已保存" in text and run.state.phase == "等待领奖" and not getattr(run, "battle_finished", False):
        return "楼层保存提示"
    return ""


def recover_frame(run, halt):
    """True 表示已拦截本帧。重试时必须重新经过本来的角色、结算和前景校验。"""
    guard = getattr(run, "_recovery", None)
    if not guard or guard.floor != run.state.floor:
        guard = run._recovery = _Recovery(run.state.floor)
    now = time.monotonic()
    if _connection(run, guard, now, halt):
        return True
    # 单页计时可被 OCR 闪烁或两页互跳绕过。floor_since 由确认换层、重打入场重置，
    # 已扣除断线时长。临界时给正在核对的新楼层或重试 HUD 留出第二帧。
    elapsed = now - getattr(run, "floor_since", now)
    if elapsed >= _ATTEMPT_LIMIT:
        observed = read_floor(run.items)
        verifying = observed and (not run.state.floor or observed[0] == run.state.floor + 1
                                  or (run.retry.requested and observed[0] == run.state.floor))
        if not verifying or elapsed >= _ATTEMPT_LIMIT + 5:
            raise halt("本次尝试 10 分钟仍未确认换层或完成结算，已停止并保留本局进度")
    if run.state.trial or run.retry.started is not None or getattr(run, "gate_recovery_phase", None):
        return False
    page = _screen(run)
    if not page:
        if run.text:
            guard.page = ""
        return False
    if signet_detail_open(run.items):
        return False
    if page != guard.page:
        guard.page, guard.since = page, now
        guard.attempts, guard.allow_at = 0, now
    if now - guard.since >= _PAGE_LIMIT:
        raise halt(f"「{page}」30 秒仍未切换，已停止重复操作并保留现场")
    if page == "楼层保存提示":
        # 已经保存但没有出现选印或门时，用现有的暂停→继续路径刷新一次 HUD。
        if (not guard.saved_pause and now - guard.since >= 12 and run.state.role_verified
                and run.state.build_verified and not run.settlement_requested and not run.final_clear
                and run.enter_pending is None and not run.signet_page() and "请选择下一层" not in run.text
                and (floor := read_floor(run.items)) and floor[0] == run.state.floor
                and read_score(run.items) is not None and run.arena()):
            guard.saved_pause = True
            run.start_gate_pause_recovery()
            return True
        return False
    if page == "暂停核对刻印":
        return False  # 允许原逻辑滚动查找；仅限制总停留时间
    # 首次立即处理，后面留出 2、4、8 秒复核。动作最多四次，不因点击成功清零。
    if guard.attempts >= 4 or now < guard.allow_at:
        return True
    guard.attempts += 1
    guard.allow_at = now + 2 ** guard.attempts
    if guard.attempts > 1 and page == "跳过剧情确认" and not run.story_page():
        return run.click_text("^确认$", [650, 420, 380, 160], .7, hold=.2)
    return False
