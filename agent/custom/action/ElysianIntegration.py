"""原往世乐土任务与关内执行器的连接；复用宿主 Context，不创建控制器。"""
import json
import re
from pathlib import Path

from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition

from .ElysianRun import (AssistantElysianRun, RunHalt, normalize_stage_text, owned_signet_page,
                         pending_settlement, settlement_matches, stage_pause_page, story_controls)
from .ElysianBuffSync import LAST_TWO_TARGETS, read_buff_targets
from ..utils import DesktopInput
from ..utils.CharacterProfiles import CHARACTER_PROFILES
from ..utils.ElysianPolicy import (DISABLABLE_FAMILIES, GATE_NAMES, choice_rows, compare_key,
                                  signet_key, normalize, read_floor, read_score, shop_page,
                                  signet_detail_open)
from ..utils.Logger import Logger


def parameters(node, section="action"):
    """兼容 Maa 返回的规范化节点和磁盘上的简写节点。"""
    node = node or {}
    value = node.get(section)
    return value.get("param", {}) if isinstance(value, dict) else node


def setting(context, name):
    value = parameters(context.get_node_data(name)).get("custom_action_param", {})
    return json.loads(value) if isinstance(value, str) else value


def action_parameters(argv):
    """读自定义动作本次收到的参数；缺失或非法时返回空字典。"""
    raw = getattr(argv, "custom_action_param", None)
    if isinstance(raw, str):
        try:
            value = json.loads(raw or "{}")
        except json.JSONDecodeError:
            return {}
    else:
        value = raw or {}
    return value if isinstance(value, dict) else {}


# 刷级链在“女武神准备出击界面”的 next 里把刻印选择排在接管前面，出击进入第一层后
# 它会先抢走初始专属刻印，所以交棒与接管都必须把 乐土关内-接管 插到这些列表最前面。
HANDOVER_NODES = (
    "乐土刷级-首层复刷-已进入女武神选择界面",
    "乐土刷级-浅层序列-已进入女武神准备战斗界面",
    "乐土刷级-减负模式-已进入女武神选择界面",
)


def node_next(context, name):
    """读取节点当前的 next；节点不存在或没有 next 时返回空列表。"""
    value = (context.get_node_data(name) or {}).get("next")
    return list(value) if isinstance(value, list) else []


def handover_patch(context, stop):
    """把 乐土关内-接管 插入出击链路最前。

    识别用的是关内接管自带的 ElysianInStage：准备界面与加载画面不命中，出击进入
    第一层（楼层 HUD、初始刻印页、对话、暂停页）才命中，因此不会抢走出击本身。
    stop=True 时命中即结束本任务，把控制权交给紧随其后的往世乐土任务。
    """
    patch = {}
    for name in HANDOVER_NODES:
        current = node_next(context, name)
        # Maa 返回规范化对象，磁盘管线则常用字符串。保留其他节点的 JumpBack 等属性。
        def is_handover(item):
            return (item.get("name") if isinstance(item, dict) else item) == "乐土关内-接管"
        if current and not is_handover(current[0]):
            patch[name] = {"next": ["乐土关内-接管"] + [item for item in current if not is_handover(item)]}
    if stop:
        patch["乐土关内-接管"] = {
            "enabled": True,
            "action": "DoNothing",
            "focus": {"Node.Recognition.Succeeded": "已进入第一层，交棒给「往世乐土」任务接管"},
            "next": [],
        }
    return patch


def parse_signet_priority(raw: str) -> list[str]:
    """按名称而非正则解析，保留刻印名中的逗号，如「浮生茫茫，百态皆苦」。"""
    if not isinstance(raw, str):
        raise ValueError("刻印名称优先级须为文本，请用 | 分隔")
    names = {}
    for part in re.split(r"[|｜;；\r\n]", raw):
        name = part.strip()
        if not name or name == "{刻印名称列表}":
            continue
        key = signet_key(name)
        if sum(c.isalpha() for c in key) < 2:
            raise ValueError(f"刻印名称「{name}」过短，请至少填写两个字")
        names.setdefault(key, name)
    return list(names.values())


def read_settings(context):
    role = setting(context, "乐土关内-角色配置")
    character = role.get("character", "窈窕谍影")
    variant = role.get("variant", "elysian_huashang")
    selected = setting(context, "乐土关内-装甲选择").get("selected")
    if selected:
        # 同一个 GUI 选项决定出战装甲与打法。仅旧配置没有选角色时才沿用流派字段。
        character = selected
        variants = CHARACTER_PROFILES.get(character, {}).get("variants", {})
        variant = next(iter(variants), "")
    if variant not in CHARACTER_PROFILES.get(character, {}).get("variants", {}):
        raise ValueError("所选角色或流派尚未适配")
    result = {"role": character, "variant": variant,
              "shop_after": [7, 15],
              "trial": setting(context, "乐土关内-试跑配置").get("trial") is True,
              "shop_enabled": bool(setting(context, "乐土关内-商店配置").get("buy", False)),
              "exclusive_priority": [], "buff_priority": [], "gate_priority": []}
    priority = setting(context, "乐土关内-刻印名称配置").get("signet_priority", "")
    result["signet_priority"] = parse_signet_priority(priority)
    disabled = setting(context, "乐土关内-禁用刻印配置").get("disabled", [])
    if not isinstance(disabled, list) or any(name not in DISABLABLE_FAMILIES for name in disabled):
        raise ValueError("禁用刻印设置无效")
    result["disabled_families"] = list(dict.fromkeys(disabled))
    expected = parameters(context.get_node_data("往世乐土-选刻印-真我刻印选择"), "recognition").get("expected", [])
    if isinstance(expected, str):
        expected = [expected]
    for item in expected:
        # 空值和未展开的 UI 占位符不是用户选择。
        if not item or "{" in item:
            continue
        for pattern in item.split("|"):
            if pattern.strip():
                re.compile(pattern.strip())
                result["exclusive_priority"].append(pattern.strip())
    if setting(context, "乐土关内-刻印配置").get("custom", False):
        for i in range(1, 11):
            node = context.get_node_data(f"往世乐土-选刻印-刻印选择-优先级_{i}") or {}
            if not node.get("enabled", True):
                continue
            templates = parameters(node, "recognition").get("template", [])
            if isinstance(templates, str):
                templates = [templates]
            for template in templates:
                category = Path(template.replace("\\", "/")).stem.removesuffix("_2")
                if category not in result["buff_priority"]:
                    result["buff_priority"].append(category)
    if setting(context, "乐土关内-选门配置").get("custom", False):
        for i in range(1, 11):
            node = context.get_node_data(f"往世乐土-寻路-选择门-优先级_{i}") or {}
            if not node.get("enabled", True):
                continue
            labels = parameters(node, "recognition").get("expected", [])
            for label in labels if isinstance(labels, list) else [labels]:
                family = GATE_NAMES.get(label)
                if family and family not in result["gate_priority"]:
                    result["gate_priority"].append(family)
    return result


EFFECTS_NODE = "乐土刷级-通用-关卡效果变化"


def deep_sequence_routes(sync_buffs, prefer_reduced):
    """进入新局前先同步增益。减负不可用时保留普通战斗入口。"""
    routes = [
        "[JumpBack]" + EFFECTS_NODE,
        "乐土战前-同步增益" if sync_buffs else "往世乐土-未选择任何增益",
        "往世乐土-已进入三位导航界面",
    ]
    if prefer_reduced:
        # 命中减负后由专用分支复核，避免点击未生效时跳回普通入口。
        routes.extend(("往世乐土-点击减负战斗", "往世乐土-点击减负战斗-文字"))
    routes.append("[JumpBack]往世乐土-点击普通战斗")
    return routes


DEEP_NODE = "往世乐土-已进入深层序列"
TEAM_NODE = "往世乐土-已进入三位导航界面"
DEPLOY_NODE = "乐土战前-确认出击"
PREPARE_FAILED = "乐土战前-准备失败停止"


def preparation_action(**params):
    return {"type": "Custom", "param": {
        "custom_action": "ElysianPreparation", "custom_action_param": params,
    }}


def mark_difficulty_verified(context, difficulty):
    """增益核对后还会回到深层页。只在同一配置内撤销难度动作并标记队伍页。"""
    team = setting(context, TEAM_NODE)
    if (team.get("step") != "team" or team.get("difficulty") != difficulty
            or setting(context, DEEP_NODE) != {"step": "difficulty", "difficulty": difficulty}):
        return False
    return context.override_pipeline({
        DEEP_NODE: {"action": "DoNothing"},
        TEAM_NODE: {"action": preparation_action(**dict(team, verified=True))},
    })


def preparation_patch(context, role, difficulty, only):
    """把原队伍页的出击后继移到复核后的点击节点，保留各资源包的跳转与 JumpBack。"""
    team = context.get_node_data(TEAM_NODE) or {}
    deploy = context.get_node_data(DEPLOY_NODE) or {}
    routed = parameters(team).get("custom_action") == "ElysianPreparation"
    original = deploy if routed else team
    if not role or only:
        # 复用资源时清除上一局的角色与难度核验结果。试跑和仅接管没有出击入口。
        patch = {DEEP_NODE: {"action": "DoNothing", "on_error": []},
                 TEAM_NODE: {"enabled": not only}, DEPLOY_NODE: {"enabled": False}}
        if routed:
            patch[TEAM_NODE].update(action=original["action"], next=original["next"], on_error=[])
        return patch
    if not deploy:
        raise ValueError("缺少战前确认出击节点")
    launch = {"enabled": True}
    # 仅实际点击出击时接回关内链。调用方若明确改为停在队伍页，保留它的停止动作和后继。
    if deploy["action"]["type"] == "Click":
        # 原版队伍节点会自循环补点。出击后旧画面可能残留数秒，不能在加载中再次选人或出击。
        successors = []
        for item in original.get("next") or ():
            name = item.get("name") if isinstance(item, dict) else item.removeprefix("[JumpBack]")
            if name not in (TEAM_NODE, DEPLOY_NODE):
                successors.append(item)
        if not successors:
            raise ValueError("无法确认出击后的关内流程")
        launch["next"] = successors
    return {
        DEEP_NODE: {"action": preparation_action(step="difficulty", difficulty=difficulty),
                    "on_error": [PREPARE_FAILED]},
        TEAM_NODE: {"enabled": True,
                    "action": preparation_action(step="team", role=role, difficulty=difficulty, verified=False),
                    "next": [DEPLOY_NODE], "on_error": [PREPARE_FAILED]},
        DEPLOY_NODE: launch,
    }


class ElysianConfigure(CustomAction):
    def run(self, context, argv):
        try:
            params = action_parameters(argv)
            # 交棒模式：克莱茵打灰只负责走到准备界面并出击，进入第一层立刻结束本任务，
            # 由紧随其后的往世乐土任务带着它自己的完整关内配置接管初始专属刻印。
            # 只能由任务选项显式开启，默认不会走到这里。
            if params.get("handoff"):
                patch = handover_patch(context, stop=True)
                # 接口层同时是每打完一把回跳的中转节点，装好之后不再重复覆盖与刷屏。
                hooked = [name for name in patch if name != "乐土关内-接管"]
                if not hooked:
                    return True
                ok = context.override_pipeline(patch)
                if ok:
                    print(f"乐土交棒配置：已在 {hooked} 最前面插入接棒节点，"
                          f"出击进入第一层后结束本任务，交给往世乐土任务接管", flush=True)
                return ok
            enabled = bool((context.get_node_data("乐土关内-角色配置") or {}).get("enabled", False))
            only = setting(context, "乐土关内-入口配置").get("stage_only") is True
            trial = setting(context, "乐土关内-试跑配置").get("trial") is True
            prefer_reduced = (not only and not trial
                              and setting(context, "乐土战前-减负配置").get("prefer_reduced") is True)
            difficulty = "" if only or trial else setting(context, "乐土战前-难度配置").get("difficulty", "")
            if not isinstance(difficulty, str):
                raise ValueError("挑战难度设置无效")
            if not enabled and (only or trial or prefer_reduced or difficulty):
                print("接管、试跑、指定难度或减负战斗需要先选好战斗角色，未发送游戏输入", flush=True)
                return False
            pending = "往世乐土-有未完成的进度-直接结算"
            resume = "往世乐土-继续未完成的挑战"
            tw = "往世乐土-未完成进度检测"
            patch = {}
            # 繁中资源的旧节点会直接点结算。即使只走原版普通战斗，也要保留已有进度。
            if context.get_node_data(tw):
                patch[tw] = {
                    "action": "DoNothing", "next": [resume] if enabled else ["乐土关内-失败停止"],
                    "focus": {"Node.Recognition.Succeeded": "检测到有未完成的乐土挑战进度"},
                    "timeout": 10000, "on_error": ["乐土关内-失败停止"],
                }
            if not enabled:
                patch.update(preparation_patch(context, "", "", False))
                patch[pending] = {"next": ["乐土关内-失败停止"]}
                patch[DEEP_NODE]["next"] = deep_sequence_routes(False, False)
                return context.override_pipeline(patch)
            config = read_settings(context)
            if config["trial"]:
                only = True
                config["shop_enabled"] = False
            # 同一份资源可能刚跑过试跑或交棒，正式任务要恢复关内接管的领奖链与提示。
            patch["乐土关内-接管"] = {
                "enabled": True,
                "action": {"type": "Custom", "param": {
                    "custom_action": "ElysianStage", "custom_action_param": config}},
                "next": ["往世乐土-打完领奖-按住alt"],
                "focus": {
                    "Node.Action.Starting": "已识别当前挑战，接管乐土关内流程",
                    "Node.Action.Succeeded": "关内通关结算完成，继续领取周常奖励",
                    "Node.Action.Failed": "关内流程未完成，已保留现场及运行记录",
                },
            }
            # 小助手原版的“真我刻印选择”是可选 OCR 节点。安卓端留空时，
            # Maa 会把空字符串当成“匹配任意 OCR 文本”，战斗 HUD 的数字也会
            # 被当成刻印并反复点击，导致流程永远进不了战斗。关内接管已经
            # 自己处理初始专属和后续刻印，因此从原版入口链移除这两个可选节点。
            # 只改当前任务的运行时覆盖，磁盘上的原版节点仍保留给桌面端/旧流程。
            # 进入第一层后由关内自循环独占画面。原版入口节点仍负责舰桥、
            # 乐土大厅、深层序列和战前配置；一旦识别到第一层初始刻印页，
            # 不再继续执行原版的刻印/领奖/跳转节点，避免同一帧与自循环抢输入。
            patch["往事乐土-乐土开始了"] = {"next": ["乐土关内-接管"]}
            # 有本局进度时只点明确的「继续挑战」。继续后直接等待关内接管，不回到出击循环。
            patch[pending] = {"next": [resume], "timeout": 10000,
                              "on_error": ["乐土关内-失败停止"]}
            patch[resume] = {
                "recognition": "OCR", "expected": ["^继续挑战$"], "roi": [630, 420, 650, 300],
                "action": "Click", "next": ["乐土关内-接管"], "timeout": 60000,
                "on_error": ["乐土关内-失败停止"],
            }
            if tw in patch:
                patch[resume]["expected"].append("^繼續挑戰$")
            lobby = "往世乐土-已进入往世乐土"
            patch[lobby] = {"next": [pending] + [
                node for node in node_next(context, lobby)
                if (node.get("name") if isinstance(node, dict) else node.removeprefix("[JumpBack]")) != pending
            ]}
            # 任务中断或小助手重启后，画面可能已经停在深层序列的
            # 战前增益页。原入口链只从“已进入往世乐土”继续向下，
            # 这时会漏掉增益节点并反复回到“启动并进入游戏”。
            # 将深层序列识别加入入口恢复分支，沿用原版增益选择流程。
            # 配置动作完成后才进入分流节点，避免框架已读取入口自身的旧 next。
            routes = ["乐土关内-接管", pending]
            if not only:
                # 残留弹窗会透出大厅入口，不能跳到启动/出击流程。
                guard = "乐土关内-保留未确认弹窗"
                patch[guard] = {
                    "recognition": "OCR", "expected": [
                        "是否放弃并结算", "是否放棄並結算", "^直接结算$", "^直接結算$",
                        "^挑战积分$", "^挑戰積分$", "挑战结束.*减负战斗", "^挑战成功$"],
                    "action": "StopTask",
                    "focus": {"Node.Action.Starting": "无法核对当前进度或成绩，保留弹窗并停止"},
                }
                routes += ["[JumpBack]" + EFFECTS_NODE, guard, "往世乐土-总任务层", "往世乐土-已进入往世乐土",
                           "往世乐土-已进入三位导航界面", "往世乐土-已进入深层序列",
                           "[JumpBack]启动并进入游戏"]
            patch["往世乐土-入口分流"] = {
                "next": routes, "timeout": 30000 if only else 60000,
                "on_error": ["乐土关内-失败停止"],
                "focus": {"Node.Action.Starting": "仅接管当前局，等待关内画面或继续挑战" if only
                          else "先检查当前游戏画面，优先接管关内进度"},
            }
            # 新资源已统一滚动条阈值。仅兼容仍要求 30 像素的旧包，沿用原区域和颜色。
            bottom = "往世乐土-增益选择-已滑动至最下方"
            if parameters(context.get_node_data(bottom), "recognition").get("count") == 30:
                patch[bottom] = {"recognition": {"type": "ColorMatch", "param": {"count": 12}}}
            # 入场及领奖流程复用原识别节点，安卓不发送 PC 的 Alt/Space/Esc。
            patch.update({
                # MuMu 上“跳过”图标由原节点识别为 [1182, 15, 36, 29]；
                # 直接点击其中心，避免 ClickKey/空格在对话阶段失效。
                "往世乐土-等爱莉说话": {
                    "action": {"type": "Click", "param": {"target": [1200, 30, 1, 1]}}
                },
                "往世乐土-战斗-对话ing": {
                    "action": {"type": "Click", "param": {"target": [1200, 30, 1, 1]}}
                },
            })
            # 领奖链的 Alt 只在安卓端禁用。桌面端游戏画面不主动唤出光标，
            # 这些点击全靠先按 Alt 才生效：禁用后表现是「点了没反应，手动按 Alt
            # 又能继续」（大厅领奖入口、左上角退出箭头都栽在这条链上）。
            # 纯键盘包把这两个节点覆盖成 DoNothing，available() 探测不到即视为
            #「不需要 Alt」，因此这里用 available() 而不是平台名判断。
            if not DesktopInput.available(context):
                patch.update({
                    "往世乐土-打完领奖-按住alt后点击进入-按住": {"action": "DoNothing"},
                    "往世乐土-打完领奖-已进入领奖入口": {"action": "DoNothing"},
                    "往世乐土-打完领奖-重置鼠标状态": {"action": "DoNothing"},
                    "往世乐土-打完领奖-领完奖点返回": {"action": {"type": "Click", "param": {"target": [42, 30, 1, 1]}}},
                })
            buff_options = setting(context, "乐土战前-同步配置")
            sync_buffs = bool(buff_options.get("enabled", False))
            last_two = buff_options.get("last_two") is True
            targets = list(LAST_TWO_TARGETS) if last_two else read_buff_targets(context)
            patch["乐土战前-同步增益"] = {
                "enabled": sync_buffs,
                "action": {"type": "Custom", "param": {
                    "custom_action": "ElysianBuffSync",
                    "custom_action_param": {"targets": targets, "last_two": last_two}
                }}
            }
            # 开启时始终同步，即使游戏保留了上一周的选择；关闭时保留原入口。
            patch.update(preparation_patch(context, config["role"], difficulty, only))
            patch[DEEP_NODE].update(next=deep_sequence_routes(sync_buffs, prefer_reduced),
                                    focus={"Node.Recognition.Succeeded": "进入深层序列，核对战前设置"})
            # 预置交棒：HANDOVER_NODES 里的三个准备界面节点属于「克莱茵打灰」的
            # 刷装甲等级链路，往世乐土任务走的是乐土导航入口链，本任务内不会命中
            # 它们；这段覆盖当前不产生实际效果，保留为后续让往世乐土直接复用
            # 刷级链路时的接棒预留。
            handover = handover_patch(context, stop=False)
            patch.update(handover)
            if config["trial"]:
                # 试跑不自动恢复旧局，也不允许成功后跳到领奖或下一场。
                patch["往世乐土-入口分流"].update(next=["乐土关内-接管"],
                    focus={"Node.Action.Starting": "试跑仅接管已进入的关内画面，等待限层核对"})
                patch["乐土关内-接管"].update(next=[], focus={
                    "Node.Action.Succeeded": "试跑已按范围停止，请查看层数和商店记录"})
            ok = context.override_pipeline(patch)
            if ok:
                print(f"乐土关内配置：{json.dumps(config, ensure_ascii=False)}", flush=True)
                if handover:
                    print(f"乐土交棒预置：已为 {list(handover)} 预留接棒插入（本任务不经过刷级链路）", flush=True)
            return ok
        except Exception as exc:
            print(f"乐土配置读取失败：{exc}", flush=True)
            return False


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


class ElysianInStage(CustomRecognition):
    def analyze(self, context, argv):
        try:
            result = context.run_recognition("乐土自动-OCR", argv.image)
            rows = [{"text": r.text, "box": list(r.box)} for r in result.all_results] if result and result.hit else []
            text = normalize_stage_text("".join(r["text"] for r in rows))
            if ("挑战得分" in text and "是否放弃" not in text and "当前挑战进度" not in text
                    and any(normalize(r["text"]) == "重新挑战本层" and 700 <= r["box"][0] <= 888
                            and 600 <= r["box"][1] < 690 for r in rows)
                    and any(normalize(r["text"]) == "直接结算" and r["box"][0] >= 990
                            and 600 <= r["box"][1] < 690 for r in rows)):
                return CustomRecognition.AnalyzeResult(box=[0, 0, 1, 1], detail={"scene": "retry"})
            # 前景弹窗会透出后面的刻印或暂停菜单。进度只交给独立的「继续挑战」节点处理。
            if any(word in text for word in ("当前挑战进度", "直接结算", "是否放弃并结算",
                                             "當前挑戰進度", "直接結算", "是否放棄並結算")):
                return None
            # 阵亡后的提示页要先点空白，下一页才显示重新挑战与结算两个独立按钮。
            if ("英桀的刻印" in text and "装甲强化" in text
                    and any(normalize(r["text"]) == "战斗失败" and 300 <= r["box"][0] <= 460
                            and 150 <= r["box"][1] <= 245 for r in rows)):
                return CustomRecognition.AnalyzeResult(box=[0, 0, 1, 1], detail={"scene": "defeat"})
            result_screen = ("点击空白处关闭界面" in text or "挑战积分" in text
                             or any(normalize(r["text"]) == "挑战成功" and r["box"][1] < 190 for r in rows))
            lobby = "命定的歧路" in text and "深层序列" in text and "抵达层数" not in text
            if result_screen or lobby:
                # 只在本任务留下近期结算记录时接管。成绩页透出大厅时必须以成绩为准。
                if not hasattr(context, "get_node_data"):
                    return None
                config = setting(context, "乐土关内-接管")
                if config.get("trial") or not config.get("role") or not config.get("variant"):
                    return None
                path = Path(__file__).resolve().parents[3] / "development-notes/pending-settlement-assistant.json"
                saved = pending_settlement(path, config["role"], config["variant"])
                if saved and (settlement_matches(rows, text, saved["score"]) if result_screen
                              else saved["result_seen"]):
                    return CustomRecognition.AnalyzeResult(box=[0, 0, 1, 1], detail={"scene": "settlement"})
                return None
            # 剧情里可能出现「选择刻印」，暂停页的追忆之证说明也会包含「真我的刻印」。
            if story_controls(rows, text):
                if not elysian_story_content(rows):
                    return None
                return CustomRecognition.AnalyzeResult(box=[0, 0, 1, 1], detail={"scene": "dialogue"})
            # 单有右上角 X 和一段中文也可能是其他玩法的说明页。
            detail = signet_detail_open(rows)
            if detail and not any(s in text for s in ("刻印列表", "刻印详情", "刻印术语", "的刻印",
                                                      "选择刻印", "当前刻印", "购买刻印", "升级刻印")):
                return None
            if detail or owned_signet_page(rows) or stage_pause_page(text):
                return CustomRecognition.AnalyzeResult(box=[0, 0, 1, 1], detail={"scene": "resume"})
            # 入场界面、战前增益、角色详情均不能触发接管。
            # 未选择时右下角按钮是灰色的，OCR 可能完全读不到“选择刻印”；
            # 用页面标题作为主判据，仍要求同时出现真我/祝福/专属内容，
            # 避免把普通战斗或战前配置页误判成刻印页。
            initial_button = any(
                "选择刻印" in r["text"] and r["box"][0] > 850 and r["box"][1] > 560
                for r in rows
            )
            initial_title = any(
                marker in text for marker in ("请选择英桀的刻印", "选择英桀的刻印", "真我的刻印")
            )
            initial = (initial_button or initial_title) and (
                "祝福" in text or "真我" in text or "专属" in text or "核心" in text
            )
            floor = read_floor(rows)
            stage_hud = bool("抵达层数-减负层" in text or (floor and (
                "抵达层数" in text or floor[1] in (17, 18))))
            # 底部整条 HUD 的 only_rec 偶尔把血量读成单个数字。先复用本帧完整 OCR，
            # 只接受血条位置的当前值/上限，避开右侧能量、助战充能和倒计时。
            health = any(280 <= r["box"][0] <= 470 and 610 <= r["box"][1] <= 674
                         and re.fullmatch(r"\d{1,5}/[1-9]\d{2,4}", normalize(r["text"]))
                         for r in rows)
            if stage_hud and not health:
                hud = context.run_recognition("角色战斗-生命HUD", argv.image)
                health = bool(hud and hud.hit)
            resumed = bool(stage_hud and (health or ("抵达层数" in text and read_score(rows) is not None)))
            anchors = {compare_key(r["text"]) for r in rows if 150 <= r["box"][1] <= 290}
            resumed |= bool("请选择下一层" in text and "传送锚点" in text and
                            (floor or len(anchors.intersection(GATE_NAMES.values())) >= 2))
            resumed |= shop_page(rows)
            resumed |= bool(initial_title and (initial_button or "当前刻印" in text)
                            and choice_rows(rows))
            if initial or resumed:
                scene = "initial_signet" if initial else "resume"
                return CustomRecognition.AnalyzeResult(box=[0, 0, 1, 1], detail={"scene": scene})
            return None
        except Exception as exc:
            print(f"乐土关内交接识别失败：{exc}", flush=True)
            return None


class ElysianStage(AssistantElysianRun):
    """只负责入场后的流程；主任务负责准备及周常领奖。"""
    stage_only = True

    def frontend(self):
        if not self.settlement_requested and (
            ("命定的歧路" in self.text and "深层序列" in self.text)
            or ("出战位" in self.text and "开始战斗" in self.text)
            or ("首领预览" in self.text and "开始战斗" in self.text)
        ):
            raise RunHalt("关内执行期间返回了准备界面，保留现场，未计作通关")
        return super().frontend()

    def run(self, context, argv):
        # 注册对象可复用，但冷却和进度不能串到下一次任务。
        self.__init__()
        logger = Logger("往世乐土", context)

        def report(message):
            logger.info(message)
            if not context.tasker.stopping:
                logger.ui(message, "cyan")

        self.report = report
        self.motion.report = report
        try:
            return super().run(context, argv)
        except Exception as exc:
            # 配置/检查点异常也不能越过 Maa 的 ctypes 回调边界。
            logger.exception(f"关内执行失败：{exc}")
            from .ElysianRun import ElysianPause
            ElysianPause().run(context, argv)
            return False
        finally:
            logger.destroy()
