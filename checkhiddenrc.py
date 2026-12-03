"""
检查实际存在、但没有在最近更改显示的编辑和日志。

程序以修订表（allrevisions）和日志表（logevents）为准，重建“这段时间本应出现在最近更改里的条目”，
再与最近更改（recentchanges）的实际内容比对，找出缺失的部分：

1. 修订表里有、最近更改里没有对应行的编辑 —— 输出 diff 链接；
2. 日志表里有、最近更改里没有对应行的日志 —— 输出 Special:Log 链接。

这套判定借鉴 mcwzh-admin-monitor 的 main.py（source=allrevisions）：判断“空修订”和“移动留下的
重定向”的依据是日志表，而不是最近更改自己的 loginfo。最近更改丢日志时，用它自己的字段反推会把
空修订当成丢失的编辑，旧版程序正是这样在 2026-11-11 报了 157 条 diff，其中真实丢失的编辑只有 1 条。

缺失的条目分四类：
* 疑似丢失：修订表或日志表里有，最近更改里没有，且无法用下述原因解释，是报告的重点；
* 删除后还原：页面被删除会连带删掉它的最近更改行，还原时不会补回来，属预期缺失；
* 修剪：最近更改只保留约 90 天，早于可查范围的条目已被修剪，无法判断是否真的丢失；
* 已排除：空修订、移动留下的重定向、被监督隐藏的条目、本来就不进最近更改的日志。

结果输出到控制台，并保存为 output 文件夹下的 txt 文件。
"""

import argparse
import gzip
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

import base

# 这几类日志本来就不会出现在最近更改，比对时直接跳过（与 mcwzh-admin-monitor 的 main.py 一致）
LOG_ACTIONS_NOT_IN_RC = {
    ("patrol", "patrol"),
    ("patrol", "autopatrol"),
    ("create", "create"),
    ("thanks", "thank"),
    ("newusers", "autocreate"),
    ("interwiki", "iw_add"),
    ("interwiki", "iw_edit"),
    ("interwiki", "iw_delete"),
    ("timedmediahandler", "resettranscode"),
}

# 日志类型和操作的中文名，与 mcwzh-admin-monitor 的 main.py 保持同一套译名
LOG_TYPE_MAP = {
    "abusefilter": "滥用过滤器日志",
    "abusefilterblockeddomainhit": "被阻止的域名访问日志",
    "abusefilterprivatedetails": "abusefilterprivatedetails日志",
    "block": "封禁日志",
    "checkuser-temporary-account": "checkuser-temporary-account日志",
    "contentmodel": "内容模型更改日志",
    "create": "页面创建日志",
    "delete": "删除日志",
    "gblblock": "全域封禁日志",
    "gblrights": "全域权限历史记录",
    "gloopcontrol": "gloopcontrol日志",
    "import": "导入日志",
    "interwiki": "跨wiki日志",
    "managetags": "标签管理日志",
    "merge": "合并日志",
    "move": "移动日志",
    "newusers": "用户创建日志",
    "oath": "oath日志",
    "patrol": "巡查日志",
    "protect": "保护日志",
    "renameuser": "用户更名日志",
    "rights": "用户权限日志",
    "smw": "语义MediaWiki日志",
    "spamblacklist": "spamblacklist日志",
    "suppress": "suppress日志",
    "tag": "标签日志",
    "thanks": "感谢日志",
    "timedmediahandler": "TimedMediaHandler日志",
    "titleblacklist": "titleblacklist日志",
    "upload": "上传日志",
}

LOG_ACTION_MAP = {
    "access": "access",
    "activate": "标签激活",
    "autocreate": "自动创建账号",
    "autopatrol": "自动标记页面版本为已巡查",
    "autopromote": "autopromote",
    "block": "封禁",
    "blockautopromote": "禁止获得自动授权",
    "byemail": "创建账号并且密码已通过电子邮件发送",
    "change": "内容模型的更改",
    "create": "创建",
    "create2": "注册用户创建账号",
    "deactivate": "标签取消激活",
    "delete": "删除",
    "delete_redir": "通过覆盖删除重定向",
    "delete_redir2": "delete_redir2",
    "dwhitelist": "全域封禁白名单移除",
    "event": "更改日志事件的可见性",
    "gblock": "全域封禁",
    "gblock2": "gblock2",
    "gunblock": "全域解封",
    "hide-afl": "hide-afl",
    "hit": "hit",
    "interwiki": "跨wiki导入",
    "iw_add": "添加跨wiki链接",
    "iw_delete": "删除跨wiki链接",
    "iw_edit": "修改跨wiki链接",
    "merge": "合并页面历史",
    "merge-into": "合并页面历史",
    "migrated": "迁移账号",
    "modify": "更改设置",
    "move": "移动页面",
    "move_prot": "移动保护设置",
    "move_redir": "移动页面覆盖重定向",
    "new": "使用非默认内容模型创建页面",
    "newusers": "newusers",
    "overwrite": "覆盖上传",
    "patrol": "标记页面版本为已巡查",
    "protect": "保护",
    "reblock": "更改封禁设置",
    "renameuser": "重命名用户",
    "resettranscode": "重置转码",
    "restore": "还原页面",
    "restoreautopromote": "允许获得自动授权",
    "revision": "更改页面版本的可见性",
    "revert": "回退至旧版本",
    "rights": "更改用户组",
    "thank": "感谢",
    "unblock": "解封",
    "unhide-afl": "unhide-afl",
    "unprotect": "移除保护",
    "update": "向修订版本添加标签",
    "upload": "上传",
    "whitelist": "全域封禁白名单添加",
}


def parse_args():  # 命令行参数只用于离线读取缓存
    parser = argparse.ArgumentParser(description="检查实际存在、但没有在最近更改显示的编辑和日志")
    parser.add_argument("--cache", metavar="目录", default="",
                        help="读取缓存的原始响应（cache/<lang>/raw），不请求服务器")
    return parser.parse_args()


def flatten_revisions(groups):  # allrevisions 按页面分组返回，摊平成一条条修订并补上所属页面
    revisions = []
    for group in groups:
        for revision in group.get("revisions", []):
            item = dict(revision)
            item["title"] = group.get("title", "")
            item["ns"] = group.get("ns", 0)
            item["pageid"] = group.get("pageid", 0)
            revisions.append(item)
    return revisions


def dedupe(items, key):  # 按 id 去重
    seen = set()
    unique = []
    for item in items:
        ident = item.get(key)
        if ident in seen:
            continue
        seen.add(ident)
        unique.append(item)
    return unique


def fetch_live(starttime, endtime):  # 从 API 取修订、日志和最近更改
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "list": "allrevisions|logevents|recentchanges",
        # 修订和日志负责“应该有什么”，最近更改只当对照表
        "arvprop": "ids|timestamp|flags|user|comment|size",
        "arvdir": "older",
        "arvlimit": "max",
        "leprop": "ids|title|type|user|timestamp|comment|details",
        "ledir": "older",
        "lelimit": "max",
        # 最近更改只需要 id 和日志信息，不取标题、摘要这些文本，省一半以上体积
        "rcprop": "ids|timestamp|loginfo",
        "rctype": "edit|new|log",
        "rcdir": "older",
        "rclimit": "max",
    }

    # MediaWiki 里 arvstart / lestart / rcstart 是较晚的一端，arvend / leend / rcend 是较早的一端，
    # 和配置里 starttime（起点，较早）、endtime（终点，较晚）的方向正好相反
    if starttime != "":
        params.update({"arvend": starttime, "leend": starttime, "rcend": starttime})

    if endtime != "":
        params.update({"arvstart": endtime, "lestart": endtime, "rcstart": endtime})

    revisions = []
    logs = []
    rc_rows = []
    continue_params = {}
    loop = 0

    while True:
        base.sleep()

        request_params = dict(params)
        request_params.update(continue_params)
        data = base.get_data(request_params)

        if "error" in data:
            print(f"API返回错误信息：{data['error']}")
            base.wait_exit()
            sys.exit(1)

        query = data.get("query", {})
        revisions.extend(flatten_revisions(query.get("allrevisions", [])))
        logs.extend(query.get("logevents", []))
        rc_rows.extend(query.get("recentchanges", []))

        loop += 1
        print(f"成功获取第{loop}组数据（修订 {len(revisions)} 条、日志 {len(logs)} 条、"
              f"最近更改 {len(rc_rows)} 行）")

        # 三个列表各有自己的 continue 键，一起带回去即可，某个列表取完后它的键自然消失
        continue_params = data.get("continue", {})
        if not continue_params:
            break

    return revisions, logs, rc_rows


def read_raw(path):  # 缓存里的每个文件都是完整的 API 响应
    with gzip.open(path, "rb") as raw_file:
        return json.loads(raw_file.read().decode("utf-8"))


def is_day_dir(name):  # 缓存按日期分目录，形如 2026-09-03
    if len(name) != 10 or name[4] != "-" or name[7] != "-":
        return False
    return name[:4].isdigit() and name[5:7].isdigit() and name[8:].isdigit()


def day_dirs(path):  # 目录下按日期分好的那些子目录
    if not os.path.isdir(path):
        return []
    return sorted(name for name in os.listdir(path)
                  if is_day_dir(name) and os.path.isdir(os.path.join(path, name)))


def dataset_files(directory, dataset):  # 某一天的某个数据集，可能有多个分页文件
    if not os.path.isdir(directory):
        return []
    return sorted(os.path.join(directory, name) for name in os.listdir(directory)
                  if name.startswith(dataset + "-") and name.endswith(".json.gz"))


def resolve_cache_root(path):  # 允许直接传 cache 目录、cache/<lang> 或 cache/<lang>/raw
    candidates = [path, os.path.join(path, "raw")]
    if os.path.isdir(path):
        for name in sorted(os.listdir(path)):
            child = os.path.join(path, name)
            candidates.append(child)
            candidates.append(os.path.join(child, "raw"))

    for candidate in candidates:
        if day_dirs(candidate):
            return candidate

    print(f"缓存目录里没有按日期存放的原始数据：{path}")
    base.wait_exit()
    sys.exit(1)


def load_cache(root, starttime, endtime):  # 从缓存读取三个列表，并按时间范围裁剪
    dates = day_dirs(root)
    if not dates:
        print(f"缓存目录是空的：{root}")
        base.wait_exit()
        sys.exit(1)

    revisions = []
    logs = []
    rc_rows = []

    for date in dates:
        directory = os.path.join(root, date)
        for path in dataset_files(directory, "revs"):
            revisions.extend(flatten_revisions(read_raw(path).get("query", {}).get("allrevisions", [])))
        for path in dataset_files(directory, "logs"):
            logs.extend(read_raw(path).get("query", {}).get("logevents", []))
        for path in dataset_files(directory, "rc"):
            rc_rows.extend(read_raw(path).get("query", {}).get("recentchanges", []))

    print(f"从缓存读取了 {len(dates)} 天（{dates[0]} ~ {dates[-1]}）的原始响应")

    def inside(timestamp):  # 时间戳是定长 ISO 串，字符串比较和按时间比较等价
        if starttime != "" and timestamp < starttime:
            return False
        if endtime != "" and timestamp > endtime:
            return False
        return True

    revisions = dedupe([item for item in revisions if inside(item["timestamp"])], "revid")
    logs = dedupe([item for item in logs if inside(item["timestamp"])], "logid")
    rc_rows = dedupe([item for item in rc_rows if inside(item["timestamp"])], "rcid")
    return revisions, logs, rc_rows


def probe_oldest_rc_live():  # 取最近更改里最旧的一条，用来判断查询范围是否已经被修剪
    data = base.get_data({
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "list": "recentchanges",
        "rcprop": "ids|timestamp",
        "rctype": "edit|new|log",
        "rcdir": "newer",
        "rclimit": 1,
    })
    rows = data.get("query", {}).get("recentchanges", [])
    return rows[0]["timestamp"] if rows else ""


def probe_oldest_rc_cache(root):  # 抓缓存时另外存了一份同样的探测结果，直接拿来用
    aux = os.path.join(root, "_aux")
    if not os.path.isdir(aux):
        return ""

    for name in reversed(sorted(os.listdir(aux))):
        path = os.path.join(aux, name, "probe-oldest-rc.json.gz")
        if not os.path.isfile(path):
            continue
        try:
            rows = read_raw(path).get("query", {}).get("recentchanges", [])
        except (OSError, json.JSONDecodeError):
            continue
        if rows:
            return rows[0]["timestamp"]
    return ""


def classify_revision(revision, page_events, oldest_rc):  # 判断这条缺失的修订属于哪种情况
    if oldest_rc != "" and revision["timestamp"] < oldest_rc:
        return "pruned"

    for log in page_events.get(revision["pageid"], []):
        if log["timestamp"] >= revision["timestamp"]:
            return "restored"

    return "lost"


def analyze(revisions, logs, rc_rows, oldest_rc):
    rc_revids = {row["revid"] for row in rc_rows if row.get("revid")}
    rc_logids = {row["logid"] for row in rc_rows if row.get("logid")}

    # 被日志代表的空修订：移动、保护、上传、导入等操作会在修订表里留下一条内容未变的修订，
    # 它在最近更改里由对应的日志行代表。日志本身丢了也不影响这里的判定，这正是和最近更改脱钩的地方。
    claimed_revids = set()
    # 保留重定向的移动会在旧标题上自动建立一条重定向，它的 revid 紧跟在移动产生的空修订之后。
    # 不能用 mw-new-redirect 标签判，也不能拿标题判，理由见 mcwzh-admin-monitor 的 main.py。
    redirect_after_move = {}

    for log in logs:
        revid = log.get("revid")
        if not revid:
            continue
        # 页面创建日志带的是创建修订本身，那条修订在最近更改里以 new 行出现，不能被日志“代表”
        if (log["type"], log["action"]) in LOG_ACTIONS_NOT_IN_RC:
            continue

        claimed_revids.add(revid)
        if log["type"] == "move" and log["action"] in ("move", "move_redir"):
            if not (log.get("params") or {}).get("suppressredirect"):
                redirect_after_move[revid + 1] = log

    # 删除和还原都会连带删掉页面的最近更改行，还原时不会补回来，属于预期缺失
    page_events = defaultdict(list)
    for log in logs:
        if log["type"] == "delete" and log["action"] in ("delete", "restore"):
            pageid = log.get("logpage") or log.get("pageid") or 0
            if pageid:
                page_events[pageid].append(log)

    excluded = {"空修订": 0, "移动重定向": 0, "已隐藏修订": 0, "不进最近更改的日志": 0, "已隐藏日志": 0}
    lost_edits = []

    for revision in revisions:
        if "user" not in revision:  # 被版本删除（监督）的修订，最近更改里同样看不到内容
            excluded["已隐藏修订"] += 1
            continue

        revid = revision["revid"]
        if revid in claimed_revids:
            excluded["空修订"] += 1
            continue
        if revid in redirect_after_move:
            excluded["移动重定向"] += 1
            continue
        if revid in rc_revids:
            continue

        revision["reason"] = classify_revision(revision, page_events, oldest_rc)
        lost_edits.append(revision)

    lost_logs = []
    for log in logs:
        if (log["type"], log["action"]) in LOG_ACTIONS_NOT_IN_RC:
            excluded["不进最近更改的日志"] += 1
            continue
        # 被监督隐藏的日志，最近更改行会被一并删除，看不到是设计如此
        if log.get("actionhidden") or log.get("suppressed"):
            excluded["已隐藏日志"] += 1
            continue
        if log.get("logid") in rc_logids:
            continue

        log["reason"] = "pruned" if oldest_rc != "" and log["timestamp"] < oldest_rc else "lost"
        lost_logs.append(log)

    # 反向校验：最近更改里有、修订表里没有的编辑行，正常应为 0，不为 0 说明取数出了问题
    revids = {revision["revid"] for revision in revisions}
    unexpected_rc = [row for row in rc_rows
                     if row["type"] in ("edit", "new") and row.get("revid") and row["revid"] not in revids]

    lost_edits.sort(key=lambda item: item["timestamp"])
    lost_logs.sort(key=lambda item: item["timestamp"])
    unexpected_rc.sort(key=lambda item: item["timestamp"])

    return {
        "lost_edits": lost_edits,
        "lost_logs": lost_logs,
        "unexpected_rc": unexpected_rc,
        "excluded": excluded,
        "rc_revids": rc_revids,
        "rc_logids": rc_logids,
    }


def format_time(timestamp):  # 转成配置里的时区
    return base.extract_from_timestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def one_line(text):  # 摘要里可能带换行，压成一行
    return " ".join(text.split()) if text else ""


def truncate(text, width=60):  # 摘要过长时截断，免得一行被撑到几千字
    return text if len(text) <= width else text[:width] + "…"


def edit_line(revision):  # 一条缺失编辑的输出行
    comment = truncate(one_line(revision.get("comment")))
    parts = [
        format_time(revision["timestamp"]),
        revision["user"],
        revision["title"],
        comment if comment else "（空）",
        f"{base.WIKI_BASE_URL}/?diff={revision['revid']}",
    ]
    return " | ".join(parts)


def log_line(log):  # 一条缺失日志的输出行
    type_str = LOG_TYPE_MAP.get(log["type"], f"{log['type']}日志")
    action_str = LOG_ACTION_MAP.get(log["action"], log["action"])

    target = log.get("title") or "（目标已隐藏）"
    params = log.get("params") or {}
    if log["type"] == "move" and params.get("target_title"):
        target = f"{target} → {params['target_title']}"

    comment = truncate(one_line(log.get("comment")))
    parts = [
        format_time(log["timestamp"]),
        log.get("user") or "（用户名已移除）",
        f"{type_str}·{action_str}",
        target,
        comment if comment else "（空）",
        f"{base.WIKI_BASE_URL}/Special:Log?logid={log['logid']}",
    ]
    return " | ".join(parts)


def build_report(result, revisions, logs, rc_rows, starttime, endtime, oldest_rc):
    lost_edits = result["lost_edits"]
    lost_logs = result["lost_logs"]
    excluded = result["excluded"]

    def pick(items, reason):
        return [item for item in items if item["reason"] == reason]

    lost_edit_lost = pick(lost_edits, "lost")
    lost_edit_restored = pick(lost_edits, "restored")
    lost_edit_pruned = pick(lost_edits, "pruned")
    lost_log_lost = pick(lost_logs, "lost")
    lost_log_pruned = pick(lost_logs, "pruned")

    lines = []
    lines.append("最近更改缺失检查")
    lines.append(f"时间范围：{starttime if starttime else '不限'} ~ {endtime if endtime else '至今'}")
    lines.append(f"数据量：修订 {len(revisions)} 条、日志 {len(logs)} 条、最近更改 {len(rc_rows)} 行")
    lines.append(f"链接前缀：{base.WIKI_BASE_URL}")

    if oldest_rc != "":
        lines.append(f"最近更改可查到的最早一条：{oldest_rc}（本地 {format_time(oldest_rc)}，"
                     f"最近更改只保留约 90 天）")
        if starttime != "" and starttime < oldest_rc:
            lines.append("警告：时间范围的起点早于这个时刻，被修剪掉的条目无法与真正的丢失区分，")
            lines.append("      它们已单独归入「五、修剪范围内缺失的条目」，不计入疑似丢失。")
    lines.append("")

    lines.append("一、概览")
    lines.append(f"  疑似丢失的编辑：{len(lost_edit_lost)} 条")
    lines.append(f"  疑似丢失的日志：{len(lost_log_lost)} 条")
    lines.append(f"  删除后还原（预期缺失）：{len(lost_edit_restored)} 条")
    lines.append(f"  修剪范围内缺失（无法判断）：编辑 {len(lost_edit_pruned)} 条、"
                 f"日志 {len(lost_log_pruned)} 条")
    lines.append("  已排除（本来就不该在最近更改里出现）：")
    lines.append("    " + "、".join(f"{name} {count} 条" for name, count in excluded.items()))
    lines.append(f"  反向复核：最近更改里有、修订表里没有的编辑 {len(result['unexpected_rc'])} 条")
    lines.append("")

    def add_section(title, items, formatter):
        lines.append(title)
        if not items:
            lines.append("  （无）")
        else:
            for item in items:
                lines.append("  " + formatter(item))
        lines.append("")

    add_section(f"二、疑似丢失的编辑（{len(lost_edit_lost)} 条）", lost_edit_lost, edit_line)
    add_section(f"三、疑似丢失的日志（{len(lost_log_lost)} 条）", lost_log_lost, log_line)
    add_section(f"四、删除后还原的修订（{len(lost_edit_restored)} 条，预期缺失）",
                lost_edit_restored, edit_line)

    pruned = lost_edit_pruned + lost_log_pruned
    pruned.sort(key=lambda item: item["timestamp"])
    # 日志也有 revid 字段（它代表的空修订），所以只能按 logid 区分是日志还是修订
    add_section(f"五、修剪范围内缺失的条目（{len(pruned)} 条，无法判断）", pruned,
                lambda item: log_line(item) if "logid" in item else edit_line(item))

    add_section(f"六、反向复核异常（{len(result['unexpected_rc'])} 条，正常应为 0）",
                result["unexpected_rc"],
                lambda row: " | ".join([format_time(row["timestamp"]), f"revid={row['revid']}",
                                        f"rcid={row['rcid']}"]))

    return lines


def main():
    args = parse_args()
    starttime, endtime = base.checkhiddenrc_get_config()

    print("启动成功", end='\n\n')

    if args.cache != "":
        # 读缓存时不登录、不发任何请求，完全离线
        print("缓存模式：不向服务器发送请求", end='\n\n')
        root = resolve_cache_root(args.cache)
        oldest_rc = probe_oldest_rc_cache(root)
        revisions, logs, rc_rows = load_cache(root, starttime, endtime)
    else:
        base.login()
        print()
        # 先探一下最近更改能查到多早，起点没填时好给出提示
        oldest_rc = probe_oldest_rc_live()
        if starttime == "" and oldest_rc != "":
            print(f"提示：未指定起点，将从最早的一条修订开始取；最近更改最早只到 {oldest_rc}，")
            print("      再往前的内容必定被判为缺失。建议在配置里填一个保留期内的 starttime。", end='\n\n')
        revisions, logs, rc_rows = fetch_live(starttime, endtime)

    print("所有数据已经获取完毕，正在处理中...")

    result = analyze(revisions, logs, rc_rows, oldest_rc)
    lines = build_report(result, revisions, logs, rc_rows, starttime, endtime, oldest_rc)

    for line in lines:
        print(line)

    current_time = datetime.now().strftime("%Y%m%d%H%M%S")
    output_filename = f"hiddenrc_{current_time}.txt"
    base.output(output_filename, "\n".join(lines) + "\n", "txt")
    print(f"结果已保存至{output_filename}")


if __name__ == "__main__":
    main()
