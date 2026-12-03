"""
检查指定用户上传的文件是否与其他文件内容重复。

程序获取指定用户的上传日志（包括新上传和覆盖上传），从中取出每次上传的文件内容的 SHA1 值，
再在文件库中查找 SHA1 相同的其他文件。SHA1 相同即文件内容完全一致，与文件名、文件描述等无关。
对每一次上传，程序还会检查该文件当前是否仍是上传时的内容、或者文件是否已被删除。

报告按文件内容分组列出重复的文件，并注明其他文件的上传者和上传时间，便于判断是先有文件还是后来重复上传。
文件被移动（改名）后新旧标题的内容相同，程序会核对移动日志，把这部分排除在重复之外。
结果输出到控制台，并保存为 output 文件夹下的 txt 文件。

注意：已被删除的文件无法通过API查询，因此程序只能发现当前仍然存在的重复文件。
"""

import sys
import urllib.parse
from datetime import datetime

import base

IMAGE_BATCH = 50        # 每次请求检查当前文件状态的页面数
PROGRESS_STEP = 20      # 每查询多少个文件内容打印一次进度
BASE36_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def get_uploads(query_username, limit):  # 获取指定用户的上传日志
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "list": "logevents",
        "letype": "upload",
        "leuser": query_username,
        "leprop": "ids|title|type|timestamp|comment|details|user",
        "lelimit": "max",
    }

    uploads = []
    last_lecontinue = ""
    loop_count = 0

    while True:
        base.sleep()

        if last_lecontinue != "":
            last_params = params.copy()
            last_params.update({"lecontinue": last_lecontinue})
        else:
            last_params = params

        data = base.get_data(last_params)

        if "error" in data:
            print(f"API返回错误信息：{data['error']}")
            base.wait_exit()
            sys.exit(1)

        events = data.get('query', {}).get('logevents', [])
        if not events:
            break

        uploads.extend(events)

        loop_count += 1
        print(f"成功获取第{loop_count}组上传日志，共 {len(uploads)} 条")

        if limit and len(uploads) >= limit:
            del uploads[limit:]
            print(f"已达指定的检查数量，只取最近的 {len(uploads)} 条")
            break

        if 'continue' not in data:
            break

        last_lecontinue = data['continue']['lecontinue']

    return uploads


def base36_to_hex(value):  # MediaWiki的img_sha1以36进制存储，转换为常见的16进制
    return f"{int(value, 36):040x}"


def hex_to_base36(value):  # 16进制转换为36进制
    number = int(value, 16)
    if number == 0:
        return "0"

    result = ""
    while number:
        number, remainder = divmod(number, 36)
        result = BASE36_DIGITS[remainder] + result

    return result


def fetch_current_images(titles):  # 批量获取文件当前版本的信息，文件已被删除时sha1为None
    images = {}
    titles = sorted(set(titles))

    for start in range(0, len(titles), IMAGE_BATCH):
        chunk = titles[start:start + IMAGE_BATCH]

        base.sleep()

        data = base.get_data({
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "redirects": 1,
            "prop": "imageinfo",
            "iiprop": "timestamp|user|sha1|size|mime",
            "titles": "|".join(chunk),
        })

        if "error" in data:
            print(f"API返回错误信息：{data['error']}")
            base.wait_exit()
            sys.exit(1)

        query = data.get('query', {})

        # 页面被移动后旧标题会重定向到新标题，先记录标题的变化
        aliases = {}
        for key in ('normalized', 'redirects'):
            for item in query.get(key, []):
                aliases[item['from']] = item['to']

        pages = {page['title']: page for page in query.get('pages', [])}

        for title in chunk:
            current = title
            for _ in range(5):
                if current in aliases:
                    current = aliases[current]
                else:
                    break

            page = pages.get(current)
            imageinfo = (page.get('imageinfo') or [None])[0] if page else None

            images[title] = {
                "title": page['title'] if page else current,
                "sha1": imageinfo.get('sha1') if imageinfo else None,
                "timestamp": imageinfo.get('timestamp') if imageinfo else None,
                "user": imageinfo.get('user') if imageinfo else None,
                "size": imageinfo.get('size') if imageinfo else None,
                "mime": imageinfo.get('mime') if imageinfo else None,
            }

    return images


def current_title(upload, images):  # 文件现在的标题，文件被移动过时与上传时不同
    if upload.get('moved_to'):
        return upload['moved_to']

    image = images.get(upload['title'])
    return image['title'] if image else upload['title']


def fill_missing_sha1(uploads, images):  # 上传日志未提供哈希时，以当前版本的哈希代替
    for upload in uploads:
        if upload.get('params') is None:
            upload['params'] = {}

        if upload['params'].get('img_sha1'):
            continue

        image = images.get(upload['title'])
        if image and image['sha1']:
            upload['params']['img_sha1'] = hex_to_base36(image['sha1'])
            upload['sha1_from_current'] = True


def find_same_content(sha1_base36):  # 查找内容相同的全部文件
    files = []
    last_aicontinue = ""

    while True:
        base.sleep()

        params = {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "list": "allimages",
            "ailimit": "max",
            "aisha1base36": sha1_base36,
            "aiprop": "url|sha1|size|timestamp|user|mime",
        }

        if last_aicontinue != "":
            params.update({"aicontinue": last_aicontinue})

        data = base.get_data(params)

        if "error" in data:
            print(f"API返回错误信息：{data['error']}")
            return files

        files.extend(data.get('query', {}).get('allimages', []))

        if 'continue' not in data:
            break

        last_aicontinue = data['continue']['aicontinue']

    return files


def check_uploads(uploads):  # 逐个查询每种文件内容是否存在相同的文件
    hashes = list(dict.fromkeys(upload['params'].get('img_sha1') for upload in uploads
                                if upload['params'].get('img_sha1')))

    contents = {}
    total = len(hashes)
    found = 0

    for index, sha1 in enumerate(hashes, start=1):
        files = find_same_content(sha1)
        contents[sha1] = files

        if len(files) > 1:
            found += 1

        if index % PROGRESS_STEP == 0 or index == total:
            print(f"[{index}/{total}] 已查询 {index} 种文件内容，其中 {found} 种存在多个文件")

    return contents


def get_move_targets(title):  # 查询页面被移动到了哪些标题
    targets = []
    last_lecontinue = ""

    while True:
        base.sleep()

        params = {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "list": "logevents",
            "letype": "move",
            "letitle": title,
            "leprop": "title|type|timestamp|user|details",
            "lelimit": "max",
        }

        if last_lecontinue != "":
            params.update({"lecontinue": last_lecontinue})

        data = base.get_data(params)

        if "error" in data:
            print(f"API返回错误信息：{data['error']}")
            break

        for event in data.get('query', {}).get('logevents', []):
            target = (event.get('params') or {}).get('target_title')
            if target and target not in targets:
                targets.append(target)

        if 'continue' not in data:
            break

        last_lecontinue = data['continue']['lecontinue']

    return targets


def mark_moved_files(groups, images):  # 核对文件是否被移动，移动不是重复上传
    for group in groups.values():
        if not group['files']:
            continue

        file_titles = {item['title'] for item in group['files']}

        for upload in group['uploads']:
            image = images.get(upload['title'])
            if image and image['sha1']:  # 文件仍在最初上传的标题下，不可能是移动
                continue

            img_timestamp = (upload.get('params') or {}).get('img_timestamp')
            if not img_timestamp or upload.get('sha1_from_current'):
                continue

            # 移动不会改变版本的哈希值和上传时间，据此筛出可能的移动目标，避免不必要的请求
            candidates = {item['title'] for item in group['files']
                          if item.get('timestamp') == img_timestamp and item.get('user') == upload.get('user')}
            if not candidates:
                continue

            target = next((title for title in get_move_targets(upload['title']) if title in candidates), None)
            if target is None:
                continue

            upload['moved_to'] = target
            print(f"  {upload['title']} 已被移动到 {target}，不计为重复")

    for group in groups.values():
        update_group(group, images)

    return groups


def update_group(group, images):  # 重新统计与本用户上传内容相同的其他文件
    # 文件被移动后，allimages中的标题与上传时的标题不同，需按当前标题排除本用户自己上传的文件
    upload_titles = {current_title(upload, images) for upload in group['uploads']}
    group['other_files'] = [item for item in group['files'] if item['title'] not in upload_titles]

    # 当前有多个文件内容相同，或者存在不是本用户上传的文件，都说明这次上传是重复的
    group['duplicate'] = len(group['files']) >= 2 or bool(group['other_files'])

    earliest = group['uploads'][0]['timestamp']
    group['earlier_other'] = any(item.get('timestamp', '') < earliest for item in group['other_files'])


def build_groups(uploads, contents, images):  # 按文件内容将上传归类
    groups = {}
    for upload in uploads:
        sha1 = upload['params'].get('img_sha1')
        if not sha1:
            continue

        group = groups.setdefault(sha1, {
            "sha1": sha1,
            "uploads": [],
            "files": contents.get(sha1, []),
        })
        group['uploads'].append(upload)

    for group in groups.values():
        group['uploads'].sort(key=lambda item: item['timestamp'])
        group['files'].sort(key=lambda item: item.get('timestamp', ''))
        update_group(group, images)

    return groups


def format_size(size):
    if size >= 1024 * 1024:
        return f"{size:,} 字节（{size / 1024 / 1024:.1f} MB）"
    if size >= 1024:
        return f"{size:,} 字节（{size / 1024:.1f} KB）"
    return f"{size:,} 字节"


def time_text(timestamp):  # 将UTC时间转换为当前时区的时间
    return base.extract_from_timestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def time_order_text(other_timestamp, upload_timestamp):  # 比较其他文件与本次上传的先后
    delta = base.extract_from_timestamp(upload_timestamp) - base.extract_from_timestamp(other_timestamp)

    if delta.total_seconds() < 0:
        delta = -delta
        direction = "晚于"
    else:
        direction = "早于"

    if delta.days >= 1:
        return f"{direction}本用户的上传 {delta.days} 天"
    if delta.total_seconds() >= 3600:
        return f"{direction}本用户的上传 {int(delta.total_seconds() // 3600)} 小时"
    if delta.total_seconds() >= 60:
        return f"{direction}本用户的上传 {int(delta.total_seconds() // 60)} 分钟"
    return "与本用户的上传时间几乎相同"


def upload_status(upload, images):  # 文件当前的状态
    if upload.get('sha1_from_current'):
        return "无法取得此次上传的哈希，已按当前版本检查"

    image = images.get(upload['title'])
    if not image or not image['sha1']:
        if upload.get('moved_to'):
            return f"文件已移动到 {upload['moved_to']}"
        return "文件已被删除"

    if image['sha1'] == base36_to_hex(upload['params']['img_sha1']):
        text = "仍为此次上传的内容"
    else:
        text = (f"当前版本已被覆盖（现由 {image.get('user') or '未知用户'} "
                f"于 {time_text(image['timestamp'])} 上传）")

    if image['title'] != upload['title']:
        text += f"，文件已移动至 {image['title']}"

    return text


def file_link(title):
    return base.WIKI_BASE_URL + "/w/" + urllib.parse.quote(title.replace(" ", "_"), safe="/:")


def group_lines(group, index, images):
    sample = group['files'][0] if group['files'] else {}

    lines = [f"【{index}】SHA1 {base36_to_hex(group['sha1'])}"]

    if sample:
        lines.append(f"  {format_size(sample.get('size', 0))}，{sample.get('mime', '未知类型')}，"
                     f"当前有 {len(group['files'])} 个文件内容相同")
    else:
        lines.append("  当前没有内容相同的文件（相关文件可能已被删除）")

    lines.append("  本用户的上传：")
    for upload in group['uploads']:
        action = "覆盖上传" if upload.get('action') == 'overwrite' else "新上传"
        lines.append(f"    · {upload['title']}（{time_text(upload['timestamp'])}，{action}）")
        lines.append(f"      状态：{upload_status(upload, images)}")
        lines.append(f"      {file_link(upload['title'])}")

    other_files = group['other_files']
    if other_files:
        earliest = group['uploads'][0]['timestamp']
        lines.append("  内容相同的其他文件：")
        for other in other_files:
            lines.append(f"    · {other['title']}")
            lines.append(f"      上传者 {other.get('user', '未知用户')}，{time_text(other['timestamp'])}，"
                         f"{time_order_text(other['timestamp'], earliest)}，{format_size(other.get('size', 0))}")
            lines.append(f"      {file_link(other['title'])}")
    elif len(group['files']) >= 2:
        lines.append("  内容相同的文件（均为本用户上传）：")
        for other in group['files']:
            lines.append(f"    · {other['title']}（{time_text(other['timestamp'])}）")
            lines.append(f"      {file_link(other['title'])}")

    return lines


def build_report(query_username, uploads, groups, contents, images, limit):
    checked = [upload for upload in uploads if upload['params'].get('img_sha1')]
    unchecked = [upload for upload in uploads if not upload['params'].get('img_sha1')]
    overwrites = sum(1 for upload in checked if upload.get('action') == 'overwrite')

    duplicates = sorted(
        (group for group in groups.values() if group['duplicate']),
        key=lambda group: group['uploads'][0]['timestamp'],
        reverse=True,
    )
    duplicate_uploads = sum(len(group['uploads']) for group in duplicates)
    earlier = sum(1 for group in duplicates if group['earlier_other'])
    deleted = sum(1 for group in duplicates
                  if all(not (images.get(upload['title']) or {}).get('sha1') and not upload.get('moved_to')
                         for upload in group['uploads']))

    timezone_text = f"UTC+{base.timezone}" if base.timezone >= 0 else f"UTC{base.timezone}"
    scope = f"最近 {limit} 次上传" if limit else "全部上传"

    lines = [
        "重复文件检查结果",
        "",
        f"用户：{query_username}",
        f"检查时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}（{timezone_text}）",
        f"检查范围：{scope}",
        f"已检查 {len(checked)} 次上传（其中覆盖上传 {overwrites} 次），涉及 {len(contents)} 种文件内容",
        "",
        f"发现重复：{len(duplicates)} 组，涉及 {duplicate_uploads} 次上传",
    ]

    if duplicates:
        lines.append(f"其中上传时已有相同内容的：{earlier} 组")
        lines.append(f"其中上传的文件现已删除的：{deleted} 组")
    if unchecked:
        lines.append(f"无法检查的上传：{len(unchecked)} 次")
    lines.append("")

    if duplicates:
        lines.append("==== 内容重复的文件 ====")
        lines.append("")
        for index, group in enumerate(duplicates, start=1):
            lines.extend(group_lines(group, index, images))
            lines.append("")

    if unchecked:
        lines.append("==== 无法检查的上传 ====")
        lines.append("")
        for index, upload in enumerate(unchecked, start=1):
            lines.append(f"  {index}. {upload['title']}（{time_text(upload['timestamp'])}）")
            lines.append("     上传日志未提供有效的哈希值，可能已被隐藏。")
        lines.append("")

    return lines


def main():
    query_username, limit = base.checkduplicate_get_config()

    if not query_username or not query_username.strip():
        print("未在配置文件中指定要查询的用户名，请检查配置文件。")
        base.wait_exit()
        sys.exit(1)

    query_username = query_username.strip()
    current_time = datetime.now().strftime("%Y%m%d%H%M%S")

    base.login()

    print("启动成功", end='\n\n')
    print(f"正在获取「{query_username}」的上传记录……")

    uploads = get_uploads(query_username, limit)

    if not uploads:
        print("API未返回有效数据，请检查用户是否存在或用户是否上传过文件。")
        base.wait_exit()
        sys.exit(1)

    print(f"共获取到 {len(uploads)} 条上传记录\n")

    print("正在检查各文件的当前状态……")
    images = fetch_current_images([upload['title'] for upload in uploads])

    fill_missing_sha1(uploads, images)

    print("\n正在按文件内容查找相同的文件……")
    contents = check_uploads(uploads)

    groups = build_groups(uploads, contents, images)

    print("\n正在核对文件是否被移动……")
    mark_moved_files(groups, images)

    report = build_report(query_username, uploads, groups, contents, images, limit)

    output_filename = f"duplicate-{base.safe_filename(query_username)}-{current_time}.txt"
    base.output(output_filename, "\n".join(report) + "\n", "txt")

    print()
    base.print_report(report)
    print(f"\n结果已保存至{output_filename}")


if __name__ == "__main__":
    main()
