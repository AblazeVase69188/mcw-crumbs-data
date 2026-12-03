"""
检查指定用户是否在编辑中加入了形近字符。

形近字符指的是与 ASCII 字母、数字看上去几乎没有区别的其他文字字符（如用西里尔字母“а”代替英文“a”），
以及零宽空格等不可见字符。程序对每一次编辑，比较新版本与父版本中各可疑字符的出现次数，得出该次编辑净加入的字符；
随后检查页面当前最新版本是否仍存在这些字符，最后统计加入了形近字符的页面数，以及现在仍存在形近字符的页面数和链接。
报告会列出每个字符的全部出现位置（行号、列号和语境），便于逐个核对。

结果输出到控制台，并保存为 output 文件夹下的 txt 文件。
"""

import sys
import unicodedata
import urllib.parse
from bisect import bisect_right
from collections import Counter
from datetime import datetime

import base

CONTRIBS_BATCH = 25     # 每次请求内容的编辑数，每条编辑最多需要 2 个版本
REVISION_BATCH = 50     # 每次请求内容的版本数
PAGE_BATCH = 50         # 每次请求检查最新版本的页面数
CONTEXT_RADIUS = 15     # 语境片段的半径


# 形近字符表由 Unicode 官方 confusables.txt（UTS #39，版本 18.0.0）生成：
# 1. 只保留“源字符为单个非 ASCII 字符、目标字符为单个 ASCII 字母或数字”的条目；
# 2. 只保留字母和数字（Unicode 类别 L*、N*），不包括 ×、÷ 等正文中正常使用的符号；
# 3. 排除中文、韩文正文中正常出现的字符（汉字、注音符号、谚文等）。
# 如 Unicode 版本更新，可按上述规则重新生成。
CONFUSABLES = {
    "2": "ƧϨჇᒿᘖᲷꙄꛯꝚ２𝟐𝟚𝟤𝟮𝟸🯲",
    "3": "ƷȜЗӠՅ३૩ᜂᲕⲜⳄⳌꝪꞫ３𑣊𖼻𝟑𝟛𝟥𝟯𝟹🯳",
    "4": "Ꮞꮞ４𑢯𖺂𝟒𝟜𝟦𝟰𝟺🯴",
    "5": "Ƽ５𑢻𝟓𝟝𝟧𝟱𝟻🯵",
    "6": "ϬбᏮⳒⳓⳜꕃꮾ６𑣕𝟔𝟞𝟨𝟲𝟼🯶",
    "7": "ᜪᲄ７𐓒𑣆𖺊𝟕𝟟𝟩𝟳𝟽🯷",
    "8": "Ȣȣ৪੪ꖉ８𐌚𖧾𝟖𝟠𝟪𝟴𝟾𞣋🯸",
    "9": "৭੧୨൭ⳊⳋꝮꝯ９𑢬𑣌𑣖𖧁𝟗𝟡𝟫𝟵𝟿𞋲🯹",
    "A": "ΑАᎪᗅꓮＡ𐊠𖽀𝐀𝐴𝑨𝒜𝓐𝔄𝔸𝕬𝖠𝗔𝘈𝘼𝙰𝚨𝛢𝜜𝝖𝞐",
    "B": "ΒВᏴᗷℬⲂꓐꕗꞴＢ𐊂𐊡𐌁𝐁𝐵𝑩𝓑𝔅𝔹𝕭𝖡𝗕𝘉𝘽𝙱𝚩𝛣𝜝𝝗𝞑",
    "C": "ϹСᏟℂℭⅭⲤꓚＣ𐊢𐌂𐐕𐔛𑣩𑣲𝐂𝐶𝑪𝒞𝓒𝕮𝖢𝗖𝘊𝘾𝙲",
    "D": "ᎠᗞᗪⅅⅮꓓＤ𝐃𝐷𝑫𝒟𝓓𝔇𝔻𝕯𝖣𝗗𝘋𝘿𝙳",
    "E": "ΕЕᎬℰⴹꓰꗋＥ𐊆𑢦𑢮𝐄𝐸𝑬𝓔𝔈𝔼𝕰𝖤𝗘𝘌𝙀𝙴𝚬𝛦𝜠𝝚𝞔",
    "F": "ϜߓᖴℱꓝꞘＦ𐊇𐊥𐔥𑢢𑣂𝐅𝐹𝑭𝓕𝔉𝔽𝕱𝖥𝗙𝘍𝙁𝙵𝟊",
    "G": "ԌᏀᏳꓖＧ𝐆𝐺𝑮𝒢𝓖𝔊𝔾𝕲𝖦𝗚𝘎𝙂𝙶",
    "H": "ΗНᎻᕼℋℌℍⲎꓧＨ𐋏𝐇𝐻𝑯𝓗𝕳𝖧𝗛𝘏𝙃𝙷𝚮𝛨𝜢𝝜𝞖",
    "J": "ͿЈᎫᒍꓙꞲＪ𝐉𝐽𝑱𝒥𝓙𝔍𝕁𝕵𝖩𝗝𝘑𝙅𝙹",
    "K": "ΚКᏦᛕⲔꓗＫ𐔘𝐊𝐾𝑲𝒦𝓚𝔎𝕂𝕶𝖪𝗞𝘒𝙆𝙺𝚱𝛫𝜥𝝟𝞙",
    "L": "ᏞᒪℒⅬⳐꓡＬ𐐛𐔦𑢣𑢲𖼖𝐋𝐿𝑳𝓛𝔏𝕃𝕷𝖫𝗟𝘓𝙇𝙻",
    "M": "ΜϺМᎷᗰᛖℳⅯⲘꓟＭ𐊰𐌑𐰡𝐌𝑀𝑴𝓜𝔐𝕄𝕸𝖬𝗠𝘔𝙈𝙼𝚳𝛭𝜧𝝡𝞛",
    "N": "ΝℕⲚꓠＮ𐔓𑪾𝐍𝑁𝑵𝒩𝓝𝔑𝕹𝖭𝗡𝘕𝙉𝙽𝚴𝛮𝜨𝝢𝞜",
    "O": "ΟОՕ߀ଠ೦ዐᲿⲞⵔꓳ０Ｏ𐊒𐊫𐌏𐐄𐓂𐔖𐰗𑢵𑣠𖫩𝐎𝑂𝑶𝒪𝓞𝔒𝕆𝕺𝖮𝗢𝘖𝙊𝙾𝚶𝛰𝜪𝝤𝞞𝟎𝟘𝟢𝟬𝟶𞅀𞋰🯰",
    "P": "ΡРᏢᑭℙⲢⳎꓑＰ𐊕𝐏𝑃𝑷𝒫𝓟𝔓𝕻𝖯𝗣𝘗𝙋𝙿𝚸𝛲𝜬𝝦𝞠",
    "Q": "ԚℚⵕＱ𝐐𝑄𝑸𝒬𝓠𝔔𝕼𝖰𝗤𝘘𝙌𝚀",
    "R": "ƦɌᎡᏒᖇℛℜℝꓣＲ𐒴𖼵𝐑𝑅𝑹𝓡𝕽𝖱𝗥𝘙𝙍𝚁",
    "S": "ЅՏႽჽᏕᏚᲽꓢꕶＳ𐊖𐐠𖫖𖼺𝐒𝑆𝑺𝒮𝓢𝔖𝕊𝕾𝖲𝗦𝘚𝙎𝚂",
    "T": "ΤТߠᎢⲦꓔꔋＴ𐊗𐊱𐌕𑢼𖼊𝐓𝑇𝑻𝒯𝓣𝔗𝕋𝕿𝖳𝗧𝘛𝙏𝚃𝚻𝛵𝜯𝝩𝞣",
    "U": "ՍሀᑌꓴＵ𐓎𑢸𖽂𝐔𝑈𝑼𝒰𝓤𝔘𝕌𝖀𝖴𝗨𝘜𝙐𝚄",
    "V": "Ѵ٧۷ᏙᐯⅤⴸꓦꛟＶ𐔝𐰟𑢠𖼈𝐕𝑉𝑽𝒱𝓥𝔙𝕍𝖁𝖵𝗩𝘝𝙑𝚅𞅅",
    "W": "ԜᎳᏔꓪＷ𑣦𑣯𝐖𝑊𝑾𝒲𝓦𝔚𝕎𝖂𝖶𝗪𝘞𝙒𝚆",
    "X": "ΧХᚷᳵⅩⲬⵝꓫꞳＸ𐊐𐊴𐌗𐌢𐔧𐰓𐲂𐳼𑣬𝐗𝑋𝑿𝒳𝓧𝔛𝕏𝖃𝖷𝗫𝘟𝙓𝚇𝚾𝛸𝜲𝝬𝞦",
    "Y": "ΥϒУҮߌᎩᎽⲨꓬＹ𐊲𐰠𑢤𖽃𝐘𝑌𝒀𝒴𝓨𝔜𝕐𝖄𝖸𝗬𝘠𝙔𝚈𝚼𝛶𝜰𝝪𝞤",
    "Z": "ΖჍᏃℤℨⱫⲌꓜꛉＺ𐋵𐔇𑢩𑣥𑪼𝐙𝑍𝒁𝒵𝓩𝖅𝖹𝗭𝘡𝙕𝚉𝚭𝛧𝜡𝝛𝞕",
    "a": "ɑαаꭤａ𝐚𝑎𝒂𝒶𝓪𝔞𝕒𝖆𝖺𝗮𝘢𝙖𝚊𝛂𝛼𝜶𝝰𝞪",
    "b": "ƄЬߕᏏᑲᖯｂ𐌜𝐛𝑏𝒃𝒷𝓫𝔟𝕓𝖇𝖻𝗯𝘣𝙗𝚋",
    "c": "ϲсငၚᲃᴄⅽⲥꮯｃ𐐽𝐜𝑐𝒄𝒸𝓬𝔠𝕔𝖈𝖼𝗰𝘤𝙘𝚌",
    "d": "ԁᏧᑯⅆⅾꓒｄ𐆋𝐝𝑑𝒅𝒹𝓭𝔡𝕕𝖉𝖽𝗱𝘥𝙙𝚍",
    "e": "еҽℯⅇꬲｅ𝐞𝑒𝒆𝓮𝔢𝕖𝖊𝖾𝗲𝘦𝙚𝚎",
    "f": "ſƒʄքẝꞙꬵｆ𝐟𝑓𝒇𝒻𝓯𝔣𝕗𝖋𝖿𝗳𝘧𝙛𝚏",
    "g": "ƍɡցᶃℊｇ𝐠𝑔𝒈𝓰𝔤𝕘𝖌𝗀𝗴𝘨𝙜𝚐",
    "h": "ҺһհႹᏂℎｈ𝐡𝒉𝒽𝓱𝔥𝕙𝖍𝗁𝗵𝘩𝙝𝚑",
    "i": "ıɩɪιіւᎥℹⅈⅰⲓꙇꭵｉ𑣃𝐢𝑖𝒊𝒾𝓲𝔦𝕚𝖎𝗂𝗶𝘪𝙞𝚒𝚤𝛊𝜄𝜾𝝸𝞲",
    "j": "ȷϳјյⅉｊ𝐣𝑗𝒋𝒿𝓳𝔧𝕛𝖏𝗃𝗷𝘫𝙟𝚓𝚥",
    "k": "ｋ𝐤𝑘𝒌𝓀𝓴𝔨𝕜𝖐𝗄𝗸𝘬𝙠𝚔",
    "l": "ƖǀΙІӀӏוןا١۱ߊᛁᛐℐℑℓⅠⅼⲒⵊⵏꓲꕯꞁꞮꟾ꠰ﺍﺎ１Ｉｌ𐊊𐌉𐌠𐔎𐤦𐰾𐲥𐳺𖼨𝍷𝐈𝐥𝐼𝑙𝑰𝒍𝓁𝓘𝓵𝔩𝕀𝕝𝕴𝖑𝖨𝗅𝗜𝗹𝘐𝘭𝙄𝙡𝙸𝚕𝚰𝛪𝜤𝝞𝞘𝟏𝟙𝟣𝟭𝟷𞅁𞣇𞴁𞸀𞺀🯱",
    "n": "ոռｎ𝐧𝑛𝒏𝓃𝓷𝔫𝕟𝖓𝗇𝗻𝘯𝙣𝚗",
    "o": "οσϭоօסه٥ھہە۵ߋࡀ०০੦૦୦௦౦ഠ൦๐໐ဝ၀ჿ០ᩅ᪀᪐ᲂᴏᴑℴⲟꬽﮦﮧﮨﮩﮪﮫﮬﮭﻩﻪﻫﻬｏ𐐬𐓪𐤬𐴇𑄤𑓐𑣈𑣗𝐨𝑜𝒐𝓸𝔬𝕠𝖔𝗈𝗼𝘰𝙤𝚘𝛐𝛔𝜊𝜎𝝄𝝈𝝾𝞂𝞸𝞼𞸤𞺄",
    "p": "þƿρϱϸрⲣⳏｐ𝐩𝑝𝒑𝓅𝓹𝔭𝕡𝖕𝗉𝗽𝘱𝙥𝚙𝛒𝛠𝜌𝜚𝝆𝝔𝞀𝞎𝞺𝟈",
    "q": "ԛգզｑ𝐪𝑞𝒒𝓆𝓺𝔮𝕢𝖖𝗊𝗾𝘲𝙦𝚚",
    "r": "гᴦⲅꭇꭈꮁｒ𖨙𝐫𝑟𝒓𝓇𝓻𝔯𝕣𝖗𝗋𝗿𝘳𝙧𝚛",
    "s": "ƽѕടꜱꮪｓ𐑈𑣁𝐬𝑠𝒔𝓈𝓼𝔰𝕤𝖘𝗌𝘀𝘴𝙨𝚜",
    "t": "ｔ𝐭𝑡𝒕𝓉𝓽𝔱𝕥𝖙𝗍𝘁𝘵𝙩𝚝",
    "u": "ʋυսᴜꞟꭎꭒｕ𐓶𑣘𝐮𝑢𝒖𝓊𝓾𝔲𝕦𝖚𝗎𝘂𝘶𝙪𝚞𝛖𝜐𝝊𝞄𝞾",
    "v": "νѵטᴠⅴꮩｖ𑜆𑣀𝐯𝑣𝒗𝓋𝓿𝔳𝕧𝖛𝗏𝘃𝘷𝙫𝚟𝛎𝜈𝝂𝝼𝞶",
    "w": "ɯшѡԝաᴡⲽꟺꮃꮤｗ𑜊𑜎𑜏𝐰𝑤𝒘𝓌𝔀𝔴𝕨𝖜𝗐𝘄𝘸𝙬𝚠",
    "x": "хᕁᕽᝣⅹｘ𐳂𝐱𝑥𝒙𝓍𝔁𝔵𝕩𝖝𝗑𝘅𝘹𝙭𝚡",
    "y": "ɣʏγуүყᶌỿℽⲩꭚｙ𑣄𑣜𝐲𝑦𝒚𝓎𝔂𝔶𝕪𝖞𝗒𝘆𝘺𝙮𝚢𝛄𝛾𝜸𝝲𝞬",
    "z": "ᴢⱬⲍⴭꮓｚ𝐳𝑧𝒛𝓏𝔃𝔷𝕫𝖟𝗓𝘇𝘻𝙯𝚣",
}

# 形近字符 -> 对应的 ASCII 字符
CHAR_TO_ASCII = {
    confusable: ascii_char
    for ascii_char, confusables in CONFUSABLES.items()
    for confusable in confusables
}

# 不可见字符的码位区间（闭区间）：Unicode 的 Cf 类字符，以及若干零宽填充字符
INVISIBLE_RANGES = (
    (0x00AD, 0x00AD),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x115F, 0x1160),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0x3164, 0x3164),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF9, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0001, 0xE0001),
    (0xE0020, 0xE007F),
)

INVISIBLE_CODEPOINTS = frozenset(
    codepoint
    for start, end in INVISIBLE_RANGES
    for codepoint in range(start, end + 1)
)


def is_suspicious(char):  # 判断字符是否形近 ASCII 字母或数字，或者不可见
    return char in CHAR_TO_ASCII or ord(char) in INVISIBLE_CODEPOINTS


def get_user_contribs(query_username):  # 获取指定用户的全部编辑
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "list": "usercontribs",
        "uclimit": "max",
        "ucuser": query_username,
        "ucprop": "ids|title|timestamp",
        "ucdir": "newer",
    }

    contribs = []
    last_uccontinue = ""
    loop_count = 0

    while True:
        base.sleep()

        if last_uccontinue != "":
            last_params = params.copy()
            last_params.update({"uccontinue": last_uccontinue})
        else:
            last_params = params

        contribs_data = base.get_data(last_params)

        if "error" in contribs_data:
            print(f"API返回错误信息：{contribs_data['error']}")
            base.wait_exit()
            sys.exit(1)

        contribs.extend(contribs_data['query']['usercontribs'])

        loop_count += 1
        print(f"成功获取第{loop_count}组数据")

        if 'continue' not in contribs_data:
            break

        last_uccontinue = contribs_data['continue']['uccontinue']

    return contribs


def extract_content(revision):  # 取出revision的正文，内容被隐藏时返回None
    main_slot = revision.get("slots", {}).get("main", {})
    if "content" in main_slot:
        return main_slot["content"]
    return revision.get("content")


def fetch_revision_contents(revids):  # 批量获取指定版本的正文
    contents = {}
    revids = [revid for revid in revids if revid]

    for start in range(0, len(revids), REVISION_BATCH):
        chunk = revids[start:start + REVISION_BATCH]

        base.sleep()

        data = base.get_data({
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "prop": "revisions",
            "revids": "|".join(str(revid) for revid in chunk),
            "rvprop": "ids|content",
            "rvslots": "main",
        })

        for page in data.get('query', {}).get('pages', []):
            for revision in page.get('revisions', []):
                contents[revision['revid']] = extract_content(revision)

    return contents


def fetch_latest_revisions(pageids):  # 获取各页面当前最新版本的正文
    # rvlimit不能用于多个页面，因此先取各页面的最新版本号，再按版本号批量获取正文
    last_revids = {}
    pageids = sorted(pageids)

    for start in range(0, len(pageids), PAGE_BATCH):
        chunk = pageids[start:start + PAGE_BATCH]

        base.sleep()

        data = base.get_data({
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "prop": "info",
            "pageids": "|".join(str(pageid) for pageid in chunk),
        })

        for page in data.get('query', {}).get('pages', []):
            if page.get('missing') or not page.get('lastrevid'):
                last_revids[page['pageid']] = (None, page.get('title', ""))
            else:
                last_revids[page['pageid']] = (page['lastrevid'], page.get('title', ""))

    contents = fetch_revision_contents([revid for revid, _ in last_revids.values()])

    latest = {}
    for pageid, (revid, title) in last_revids.items():
        if revid:
            latest[pageid] = {
                "revid": revid,
                "title": title,
                "content": contents.get(revid),
            }
        else:
            latest[pageid] = {"revid": None, "title": title, "content": None}

    return latest


def count_suspicious(text):  # 统计文本中各形近字符、不可见字符的出现次数
    counts = Counter()
    for char, count in Counter(text).items():
        if is_suspicious(char):
            counts[char] = count
    return counts


def context_snippet(text, index):  # 截取字符所在行的一小段语境，便于人工判断
    line_start = text.rfind("\n", 0, index) + 1
    line_end = text.find("\n", index)
    if line_end == -1:
        line_end = len(text)

    start = max(line_start, index - CONTEXT_RADIUS)
    end = min(line_end, index + CONTEXT_RADIUS + 1)

    snippet = text[start:index] + "【" + text[index] + "】" + text[index + 1:end]
    if start > line_start:
        snippet = "…" + snippet
    if end < line_end:
        snippet = snippet + "…"

    return " ".join(snippet.split())


def content_line_starts(text):  # 各行的起始位置，用于计算行号和列号
    starts = [0]
    for index, char in enumerate(text):
        if char == "\n":
            starts.append(index + 1)
    return starts


def find_occurrences(text, char):  # 字符在文本中的全部位置
    positions = []
    index = text.find(char)
    while index != -1:
        positions.append(index)
        index = text.find(char, index + 1)
    return positions


def record_finding(findings, edit, added, new_content):
    # 页面被删除时可能没有pageid，此时以标题作为键
    page_key = edit.get('pageid') or edit['title']
    page = findings.setdefault(page_key, {
        "title": edit['title'],
        "chars": Counter(),
        "sources": {},  # 字符 -> (首次加入该字符的版本，该版本正文)
        "revids": [],
    })

    for char, count in added.items():
        page['chars'][char] += count
        if char not in page['sources']:
            page['sources'][char] = (edit['revid'], new_content)

    page['revids'].append(edit['revid'])


def check_edits(contribs):  # 逐次编辑比较新版本与父版本，找出净加入的形近字符
    findings = {}
    checked = 0
    skipped = 0
    total = len(contribs)

    for start in range(0, total, CONTRIBS_BATCH):
        chunk = contribs[start:start + CONTRIBS_BATCH]

        revids = set()
        for edit in chunk:
            revids.add(edit['revid'])
            if edit.get('parentid'):
                revids.add(edit['parentid'])

        contents = fetch_revision_contents(sorted(revids))

        for edit in chunk:
            new_content = contents.get(edit['revid'])
            parentid = edit.get('parentid') or 0
            old_content = contents.get(parentid) if parentid else ""

            # 版本正文被删除隐藏时无法比较，跳过
            if new_content is None or (parentid and old_content is None):
                skipped += 1
                continue

            checked += 1

            added = count_suspicious(new_content) - count_suspicious(old_content)
            if added:
                record_finding(findings, edit, added, new_content)

        print(f"[{min(start + CONTRIBS_BATCH, total)}/{total}] 已检查 {checked} 次编辑，发现 {len(findings)} 个页面")

    return findings, checked, skipped


def compare_with_latest(findings, latest):  # 检查页面最新版本是否仍存在这些字符
    for pageid, page in findings.items():
        latest_page = latest.get(pageid)
        page['latest_revid'] = latest_page['revid'] if latest_page else None
        page['accessible'] = bool(latest_page) and latest_page['content'] is not None
        page['latest_content'] = latest_page['content'] if page['accessible'] else None
        page['remaining'] = Counter()

        # 页面可能已经被移动，标题以当前标题为准
        if latest_page and latest_page['title']:
            page['title'] = latest_page['title']

        if not page['accessible']:
            continue

        latest_counts = Counter(latest_page['content'])
        for char in page['chars']:
            count = latest_counts.get(char, 0)
            if count:
                page['remaining'][char] = count


def format_char(char):
    name = unicodedata.name(char, "未知字符")
    target = CHAR_TO_ASCII.get(char)
    kind = f"形似 {target}" if target else "不可见"
    return f"U+{ord(char):04X} {kind}（{name}）"


def page_link(title):
    return f"{base.WIKI_BASE_URL}/w/" + urllib.parse.quote(title.replace(" ", "_"), safe="/:")


def page_lines(page, index):
    lines = [
        f"  {index}. {page['title']}",
        f"     {page_link(page['title'])}",
    ]

    latest_content = page.get('latest_content')
    latest_starts = content_line_starts(latest_content) if latest_content else []
    starts_cache = {}

    for char, count in page['chars'].most_common():
        remaining = page['remaining'].get(char, 0)

        if remaining:  # 当前版本仍有该字符，列出现位置
            content = latest_content
            starts = latest_starts
            label = "当前版本"
            status = f"加入 {count} 处，当前仍有 {remaining} 处"
        else:  # 该字符已经不存在，列出加入它的那个版本中的位置
            revid, content = page['sources'][char]
            if revid not in starts_cache:
                starts_cache[revid] = content_line_starts(content)
            starts = starts_cache[revid]
            label = f"编辑版本 {revid}"
            status = f"加入 {count} 处，现已不存在"

        lines.append(f"     {format_char(char)}，{status}")

        for position in find_occurrences(content, char):
            line_number = bisect_right(starts, position)
            column = position - starts[line_number - 1] + 1
            snippet = context_snippet(content, position)
            lines.append(f"       {label} 第 {line_number} 行第 {column} 列：{snippet}")

    diffs = "、".join(f"{base.WIKI_BASE_URL}/w/Special:Diff/{revid}" for revid in page['revids'])
    lines.append(f"     相关编辑：{diffs}")

    if page['latest_revid']:
        lines.append(f"     当前版本：{base.WIKI_BASE_URL}/w/Special:Diff/{page['latest_revid']}")

    return lines


def build_report(query_username, total_edits, checked, skipped, findings):
    still_present = []
    fixed = []
    inaccessible = []

    for page in findings.values():
        if not page['accessible']:
            inaccessible.append(page)
        elif page['remaining']:
            still_present.append(page)
        else:
            fixed.append(page)

    timezone_text = f"UTC+{base.timezone}" if base.timezone >= 0 else f"UTC{base.timezone}"

    lines = [
        "形近字符检查结果",
        "",
        f"用户：{query_username}",
        f"检查时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}（{timezone_text}）",
        f"编辑总数：{total_edits}，已检查 {checked} 次，跳过 {skipped} 次",
        "",
        f"加入了形近字符的页面：{len(findings)}",
        f"现在仍存在形近字符的页面：{len(still_present)}",
    ]
    if inaccessible:
        lines.append(f"页面已删除或无法读取：{len(inaccessible)}")
    lines.append("")

    sections = [
        ("现在仍存在形近字符的页面", still_present),
        ("曾经存在、现已不存在形近字符的页面", fixed),
        ("页面已删除或无法读取", inaccessible),
    ]

    for title, pages in sections:
        if not pages:
            continue

        lines.append(f"==== {title} ====")
        lines.append("")
        for index, page in enumerate(sorted(pages, key=lambda item: item['title']), start=1):
            lines.extend(page_lines(page, index))
        lines.append("")

    return lines


def main():
    query_username = base.checkhomoglyph_get_config()

    if not query_username or not query_username.strip():
        print("未在配置文件中指定要查询的用户名，请检查配置文件。")
        base.wait_exit()
        sys.exit(1)

    query_username = query_username.strip()
    current_time = datetime.now().strftime("%Y%m%d%H%M%S")

    base.login()

    print("启动成功", end='\n\n')
    print(f"正在获取「{query_username}」的编辑记录……")

    contribs = get_user_contribs(query_username)

    if not contribs:
        print("API未返回有效数据，请检查用户是否存在或用户是否有编辑。")
        base.wait_exit()
        sys.exit(1)

    print(f"共获取到 {len(contribs)} 条编辑记录\n")
    print("正在检查每次编辑加入的字符……")

    findings, checked, skipped = check_edits(contribs)

    if findings:
        print("\n正在检查页面当前最新版本……")
        pageids = [pageid for pageid in findings if isinstance(pageid, int)]
        latest = fetch_latest_revisions(pageids)
        compare_with_latest(findings, latest)

    report = build_report(query_username, len(contribs), checked, skipped, findings)
    output_filename = f"homoglyph-{base.safe_filename(query_username)}-{current_time}.txt"
    base.output(output_filename, "\n".join(report) + "\n", "txt")

    print()
    base.print_report(report)
    print(f"\n结果已保存至{output_filename}")


if __name__ == "__main__":
    main()
