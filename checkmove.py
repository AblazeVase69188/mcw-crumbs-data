"""
查询指定用户的页面移动操作，检查移动前的旧页面名是否仍有链入。
如果发现未清理的链入，打印 Special:WhatLinksHere 链接供用户检查。

结果输出到控制台。
"""

import sys
import urllib.parse

import base

LOG_LIMIT = 500     # 移动日志每次请求的上限


def get_move_logs(query_username, limit):  # 获取指定用户的移动日志
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "list": "logevents",
        "letype": "move",
        "leuser": query_username,
        "leprop": "title",  # 只需要标题
        "lelimit": min(limit, LOG_LIMIT),
    }

    data = base.get_data(params)

    if "error" in data:
        print(f"API返回错误信息：{data['error']}")
        base.wait_exit()
        sys.exit(1)

    return data.get("query", {}).get("logevents", [])


def backlink_props(ns):  # 按命名空间选择要查询的链入属性
    if ns == 6:
        # File命名空间：检查文件使用情况（嵌入该文件的页面）
        return "fileusage", "fuprop", "fulimit"
    # 其他命名空间：检查wiki链接
    return "linkshere", "lhprop", "lhlimit"


def check_old_title(title, ns):  # 查询旧页面名当前是否存在，以及它的链入
    prop_name, prop_param, limit_param = backlink_props(ns)

    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "prop": f"info|{prop_name}",  # 同时查询旧标题当前是否存在
        "titles": title,
        prop_param: "title",
        limit_param: 10,  # 最多取10条，非空即说明有问题
    }

    data = base.get_data(params)

    if "error" in data:
        print(f"API返回错误信息：{data['error']}")
        base.wait_exit()
        sys.exit(1)

    pages = data.get("query", {}).get("pages", [])
    if not pages:
        return True, []

    page = pages[0]
    return not page.get("missing"), page.get(prop_name) or []


def whatlinks_url(title):  # 构造Special:WhatLinksHere检查链接
    # MediaWiki页面URL中空格替换为下划线
    encoded_title = urllib.parse.quote(title.replace(" ", "_"), safe=":/")
    return f"{base.WIKI_BASE_URL}/w/Special:WhatLinksHere/{encoded_title}"


def main():
    query_username, limit = base.checkmove_get_config()

    if not query_username or not query_username.strip():
        print("未在配置文件中指定要查询的用户名，请检查配置文件。")
        base.wait_exit()
        sys.exit(1)

    query_username = query_username.strip()

    if limit < 1:
        print("检查数量小于1，已重置为1")
        limit = 1
    elif limit > LOG_LIMIT:
        print(f"检查数量超过上限，已重置为{LOG_LIMIT}")
        limit = LOG_LIMIT

    base.login()

    print("启动成功", end='\n\n')
    print(f"正在查询「{query_username}」最近的 {limit} 次移动操作……")

    logevents = get_move_logs(query_username, limit)

    if not logevents:
        print("未找到任何移动操作。")
        base.wait_exit()
        sys.exit(1)

    total = len(logevents)
    print(f"共获取到 {total} 条移动记录。\n")

    issues_found = 0
    skipped_exist = 0

    for index, event in enumerate(logevents, start=1):
        old_title = event["title"]  # 移动前的页面名（含命名空间前缀）
        ns = event["ns"]  # 命名空间编号

        base.sleep()

        exists, backlinks = check_old_title(old_title, ns)

        # 旧标题当前仍存在（例如保留了重定向、页面被重建，或有其他页面移动到了该名称）：
        # 链入依然指向一个有效页面，不算失效链接，直接跳过
        if exists:
            skipped_exist += 1
            continue

        if not backlinks:
            continue

        issues_found += 1
        print(f"[{index}/{total}] 发现未清理的链入：")
        print(f"  移动前页面：{old_title} (ns={ns})")
        print(f"  仍链入的页面数：{len(backlinks)}+")
        for backlink in backlinks:
            print(f"    → {backlink['title']}")
        print(f"  检查链接：{whatlinks_url(old_title)}")
        print()

    if issues_found == 0:
        print("未发现未清理的链入，所有移动操作都已妥善处理。")
    else:
        print(f"共发现 {issues_found} 个移动操作存在未清理的链入，请逐一检查。")

    if skipped_exist:
        print(f"（另有 {skipped_exist} 个旧标题当前仍存在，其链入未失效，已跳过）")


if __name__ == "__main__":
    main()
