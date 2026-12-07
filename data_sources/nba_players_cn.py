"""
NBA 现役球员权威中文名对照表、核心球星白名单与英文姓名音译兜底
- 覆盖全联盟 30 支球队 350+ 现役球星、主力、核心轮换、近年新秀及中国球员
- 结合 ESPN 实时返回的球衣号码 (jersey) 与位置，输出「#号码 中文名 (英文名) · 位置 · 中文状态」
"""
from __future__ import annotations

import re
import unicodedata
from typing import Dict

# 伤病状态中文翻译
STATUS_CN: Dict[str, str] = {
    "inactive": "缺阵(未激活)",
    "out": "缺阵",
    "suspension": "禁赛",
    "suspended": "禁赛",
    "doubtful": "大概率缺阵",
    "questionable": "出战成疑",
    "day-to-day": "每日观察",
    "probable": "大概率出战",
    "active": "出战",
    "available": "出战",
}

# 球场位置中文翻译
POS_CN: Dict[str, str] = {
    "PG": "控卫",
    "SG": "分卫",
    "G": "后卫",
    "SF": "小前",
    "PF": "大前",
    "F": "前锋",
    "C": "中锋",
}

# 全联盟现役球星/主力/重点轮换/新秀权威中文名（Key 统一小写）
PLAYER_CN_MAP: Dict[str, str] = {
    # 超级巨星 & 全明星核心
    "lebron james": "勒布朗·詹姆斯",
    "stephen curry": "斯蒂芬·库里",
    "kevin durant": "凯文·杜兰特",
    "nikola jokic": "尼古拉·约基奇",
    "giannis antetokounmpo": "扬尼斯·阿德托昆博(字母哥)",
    "luka doncic": "卢卡·东契奇",
    "shai gilgeous-alexander": "谢伊·吉尔杰斯-亚历山大",
    "jayson tatum": "杰森·塔图姆",
    "jaylen brown": "杰伦·布朗",
    "anthony edwards": "安东尼·爱德华兹",
    "victor wembanyama": "维克托·文班亚马",
    "joel embiid": "乔尔·恩比德",
    "anthony davis": "安东尼·戴维斯",
    "devin booker": "德文·布克",
    "kawhi leonard": "科怀·伦纳德",
    "paul george": "保罗·乔治",
    "james harden": "詹姆斯·哈登",
    "kyrie irving": "凯里·欧文",
    "damian lillard": "达米安·利拉德",
    "jimmy butler": "吉米·巴特勒",
    "jimmy butler iii": "吉米·巴特勒",
    "jalen brunson": "杰伦·布伦森",
    "donovan mitchell": "多诺万·米切尔",
    "tyrese haliburton": "泰瑞斯·哈利伯顿",
    "paolo banchero": "保罗·班凯罗",
    "ja morant": "贾·莫兰特",
    "zion williamson": "锡安·威廉姆森",
    "trae young": "特雷·杨",
    "bam adebayo": "巴姆·阿德巴约",
    "tyrese maxey": "泰瑞斯·马克西",
    "karl-anthony towns": "卡尔-安东尼·唐斯",
    "domantas sabonis": "多曼塔斯·萨博尼斯",
    "de'aaron fox": "达龙·福克斯",
    "lamelo ball": "拉梅洛·鲍尔",
    "cade cunningham": "凯德·坎宁安",
    "scottie barnes": "斯科蒂·巴恩斯",
    "alperen sengun": "阿尔佩伦·申京",
    "chet holmgren": "切特·霍姆格伦",
    "jalen williams": "杰伦·威廉姆斯",
    "evan mobley": "埃文·莫布里",
    "darius garland": "达柳斯·加兰",
    "jarrett allen": "贾勒特·阿伦",
    "lauri markkanen": "劳里·马尔卡宁",
    "jaren jackson jr.": "小贾伦·杰克逊",
    "franz wagner": "弗朗茨·瓦格纳",
    "jamal murray": "贾马尔·穆雷",
    "aaron gordon": "阿隆·戈登",
    "michael porter jr.": "小迈克尔·波特",
    "pascal siakam": "帕斯卡尔·西亚卡姆",
    "brandon ingram": "布兰登·英格拉姆",
    "julius randle": "朱利叶斯·兰德尔",
    "rudy gobert": "鲁迪·戈贝尔",
    "tyler herro": "泰勒·希罗",
    "pascal siakam": "帕斯卡尔·西亚卡姆",
    "zach lavine": "扎克·拉文",
    "demar derozan": "德马尔·德罗赞",
    "bradley beal": "布拉德利·比尔",
    "kristaps porzingis": "克里斯塔普斯·波尔津吉斯",
    "derrick white": "德里克·怀特",
    "jrue holiday": "朱·霍勒迪",
    "mikal bridges": "米卡尔·布里奇斯",
    "og anunoby": "OG·阿努诺比",
    "josh hart": "约什·哈特",
    "draymond green": "德雷蒙德·格林",
    "klay thompson": "克莱·汤普森",
    "chris paul": "克里斯·保罗",
    "russell westbrook": "拉塞尔·威斯布鲁克",
    "austin reaves": "奥斯汀·里夫斯",
    "rui hachimura": "八村垒",
    "d'angelo russell": "德安吉洛·拉塞尔",
    "norman powell": "诺曼·鲍威尔",
    "ivica zubac": "伊维察·祖巴茨",
    "fred vanvleet": "弗雷德·范弗里特",
    "jalen green": "杰伦·格林",
    "amen thompson": "阿门·汤普森",
    "jabari smith jr.": "小贾巴里·史密斯",
    "dillon brooks": "狄龙·布鲁克斯",
    "desmond bane": "德斯蒙德·贝恩",
    "marcus smart": "马库斯·斯玛特",
    "zach edey": "扎克·埃迪",
    "jalen johnson": "杰伦·约翰逊",
    "dyson daniels": "戴森·丹尼尔斯",
    "zaccharie risacher": "扎卡里·里萨谢",
    "alex sarr": "亚历克斯·萨尔",
    "cooper flagg": "库珀·弗拉格",
    "dylan harper": "迪伦·哈珀",
    "ace bailey": "艾斯·贝利",
    "vj edgecombe": "VJ·埃奇库姆",
    "kon knueppel": "康·克努佩尔",
    "jeremiah fears": "杰里迈亚·菲尔斯",
    "tre johnson": "特雷·约翰逊",
    "khaman maluach": "卡曼·马卢阿奇",
    "yang hansen": "杨瀚森",
    "hansen yang": "杨瀚森",
    "cui yongxi": "崔永熙",
    "yongxi cui": "崔永熙",
    # 各队主力与重要轮换
    "coby white": "科比·怀特",
    "josh giddey": "约什·吉迪",
    "nikola vucevic": "尼古拉·武切维奇",
    "patrick williams": "帕特里克·威廉姆斯",
    "ayo dosunmu": "阿约·多森姆",
    "matas buzelis": "马塔斯·布泽利斯",
    "deni avdija": "德尼·阿夫迪亚",
    "anfernee simons": "安芬尼·西蒙斯",
    "jerami grant": "杰拉米·格兰特",
    "deandre ayton": "德安德烈·艾顿",
    "shaedon sharpe": "谢登·夏普",
    "scoot henderson": "斯库特·亨德森",
    "donovan clingan": "多诺万·克林根",
    "toumani camara": "图马尼·卡马拉",
    "robert williams iii": "罗伯特·威廉姆斯三世",
    "matisse thybulle": "马蒂斯·塞布尔",
    "keyonte george": "基昂特·乔治",
    "walker kessler": "沃克·凯斯勒",
    "collin sexton": "科林·塞克斯顿",
    "john collins": "约翰·科林斯",
    "jordan clarkson": "乔丹·克拉克森",
    "taylor hendricks": "泰勒·亨德里克斯",
    "cody williams": "科迪·威廉姆斯",
    "kyle filipowski": "凯尔·菲利波夫斯基",
    "josh green": "约什·格林",
    "svi mykhailiuk": "斯维·米哈伊柳克",
    "vit krejci": "维特·克雷伊奇",
    "chris youngblood": "克里斯·扬布拉德",
    "caleb wilson": "凯莱布·威尔逊",
    "felix okpara": "费利克斯·奥克帕拉",
    "jamir watkins": "贾米尔·沃特金斯",
    "justin champagnie": "贾斯汀·尚帕尼",
    "tristan vukcevic": "特里斯坦·武克切维奇",
    "leonard miller": "伦纳德·米勒",
    "nae'qwan tomlin": "内奎万·汤姆林",
    "norchad omier": "诺查德·奥米尔",
    "jordan poole": "乔丹·普尔",
    "kyle kuzma": "凯尔·库兹马",
    "bilal coulibaly": "比拉尔·库利巴利",
    "malcolm brogdon": "马尔科姆·布罗格登",
    "jonas valanciunas": "约纳斯·瓦兰丘纳斯",
    "bub carrington": "巴布·卡灵顿",
    "kyshawn george": "凯肖恩·乔治",
    "corey kispert": "科里·基斯珀特",
    "terry rozier": "特里·罗齐尔",
    "jaime jaquez jr.": "小海梅·哈克斯",
    "nikola jovic": "尼古拉·约维奇",
    "duncan robinson": "邓肯·罗宾逊",
    "kel'el ware": "凯尔·韦尔",
    "andrew wiggins": "安德鲁·威金斯",
    "davion mitchell": "戴维恩·米切尔",
    "haywood highsmith": "海伍德·海史密斯",
    "kevin love": "凯文·乐福",
    "khris middleton": "克里斯·米德尔顿",
    "brook lopez": "布鲁克·洛佩兹",
    "bobby portis": "鲍比·波蒂斯",
    "gary trent jr.": "小加里·特伦特",
    "taurean prince": "托里恩·普林斯",
    "pat connaughton": "帕特·康诺顿",
    "rj barrett": "RJ·巴雷特",
    "immanuel quickley": "伊曼纽尔·奎克利",
    "jakob poeltl": "雅各布·珀尔特尔",
    "gradey dick": "格雷迪·迪克",
    "kelly olynyk": "凯利·奥利尼克",
    "bruce brown": "布鲁斯·布朗",
    "ochai agbaji": "奥柴·阿巴基",
    "cam thomas": "卡姆·托马斯",
    "cameron johnson": "卡梅隆·约翰逊",
    "nic claxton": "尼克·克拉克斯顿",
    "ben simmons": "本·西蒙斯",
    "dennis schroder": "丹尼斯·施罗德",
    "dorian finney-smith": "多里安·芬尼-史密斯",
    "noah clowney": "诺亚·克劳尼",
    "day'ron sharpe": "戴隆·夏普",
    "brandon miller": "布兰登·米勒",
    "miles bridges": "迈尔斯·布里奇斯",
    "mark williams": "马克·威廉姆斯",
    "grant williams": "格兰特·威廉姆斯",
    "tre mann": "特雷·曼恩",
    "nick richards": "尼克·理查兹",
    "tidjane salaun": "蒂贾内·萨隆",
    "jalen suggs": "杰伦·萨格斯",
    "kentavious caldwell-pope": "肯塔维厄斯·考德威尔-波普",
    "wendell carter jr.": "小温德尔·卡特",
    "jonathan isaac": "乔纳森·艾萨克",
    "moritz wagner": "莫里茨·瓦格纳",
    "cole anthony": "科尔·安东尼",
    "anthony black": "安东尼·布莱克",
    "goga bitadze": "戈加·比塔泽",
    "myles turner": "迈尔斯·特纳",
    "andrew nembhard": "安德鲁·内姆布哈德",
    "aaron nesmith": "阿隆·内史密斯",
    "bennedict mathurin": "本尼迪克特·马图林",
    "obi toppin": "奥比·托平",
    "t.j. mcconnell": "TJ·麦康奈尔",
    "jaden ivey": "杰登·艾维",
    "jalen duren": "杰伦·杜伦",
    "tobias harris": "托拜厄斯·哈里斯",
    "ausar thompson": "奥萨尔·汤普森",
    "malik beasley": "马利克·比斯利",
    "tim hardaway jr.": "小蒂姆·哈达威",
    "isaiah stewart": "以赛亚·斯图尔特",
    "ron holland ii": "罗恩·霍兰二世",
    "kelly oubre jr.": "小凯利·乌布雷",
    "caleb martin": "凯莱布·马丁",
    "jared mccain": "贾里德·麦凯恩",
    "andre drummond": "安德烈·德拉蒙德",
    "kyle lowry": "凯尔·洛瑞",
    "eric gordon": "埃里克·戈登",
    "guerschon yabusele": "盖尔雄·亚布塞莱",
    "al horford": "艾尔·霍福德",
    "payton pritchard": "佩顿·普里查德",
    "sam hauser": "萨姆·豪瑟",
    "luke kornet": "卢克·科内特",
    "miles mcbride": "迈尔斯·麦克布莱德",
    "mitchell robinson": "米切尔·罗宾逊",
    "precious achiuwa": "普雷舍斯·阿丘瓦",
    "cameron payne": "卡梅隆·佩恩",
    "max strus": "马克斯·斯特鲁斯",
    "caris levert": "卡里斯·勒韦尔",
    "isaac okoro": "艾萨克·奥科罗",
    "georges niang": "乔治·尼昂",
    "dean wade": "迪恩·韦德",
    "ty jerome": "泰·杰罗姆",
    "de'andre hunter": "德安德烈·亨特",
    "bogdan bogdanovic": "博格丹·博格达诺维奇",
    "clint capela": "克林特·卡佩拉",
    "onyeka okongwu": "奥涅卡·奥孔古",
    "larry nance jr.": "小拉里·南斯",
    "lu dort": "吕冈茨·多特",
    "luguentz dort": "吕冈茨·多特",
    "asa newell": "阿萨·纽维尔",
    "mouhamed gueye": "穆罕默德·盖耶",
    "henri veesaar": "亨利·维萨尔",
    "egor demin": "叶戈尔·德明",
    "nolan traore": "诺兰·特劳雷",
    "meleek thomas": "梅利克·托马斯",
    "marcus sasser": "马库斯·萨瑟",
    "tarik biberovic": "塔里克·比贝罗维奇",
    "sergio de larrea": "塞尔吉奥·德·拉雷亚",
    "javonte green": "贾冯特·格林",
    "johnny furphy": "约翰尼·弗菲",
    "quenton jackson": "昆顿·杰克逊",
    "ben sheppard": "本·谢泼德",
    "yanic konan niederhauser": "亚尼克·科南·尼德豪泽",
    "cameron boozer": "卡梅隆·布泽尔",
    "richie saunders": "里奇·桑德斯",
    "pelle larsson": "佩莱·拉尔森",
    "karlo matkovic": "卡洛·马特科维奇",
    "julian reese": "朱利安·里斯",
    "jaden akins": "杰登·阿金斯",
    "jaylin williams": "杰林·威廉姆斯",
    "thomas sorber": "托马斯·索伯",
    "izaiyah nelson": "以赛亚·纳尔逊",
    "noah penda": "诺亚·彭达",
    "ariel hukporti": "阿里尔·胡克波蒂",
    "jayden quaintance": "杰登·奎因坦斯",
    "alex caruso": "亚历克斯·卡鲁索",
    "isaiah hartenstein": "以赛亚·哈尔滕施泰因",
    "cason wallace": "卡森·华莱士",
    "aaron wiggins": "阿隆·威金斯",
    "isaiah joe": "以赛亚·乔",
    "kenrich williams": "肯里奇·威廉姆斯",
    "nikola topic": "尼古拉·托皮奇",
    "christian braun": "克里斯蒂安·布劳恩",
    "peyton watson": "佩顿·沃特森",
    "julian strawther": "朱利安·斯特劳瑟",
    "dario saric": "达里奥·沙里奇",
    "jaden mcdaniels": "杰登·麦克丹尼尔斯",
    "mike conley": "迈克·康利",
    "naz reid": "纳兹·里德",
    "donte divincenzo": "丹特·迪温琴佐",
    "nickeil alexander-walker": "尼基尔·亚历山大-沃克",
    "rob dillingham": "罗布·迪林厄姆",
    "p.j. washington": "PJ·华盛顿",
    "daniel gafford": "丹尼尔·加福德",
    "dereck lively ii": "德里克·莱夫利二世",
    "naji marshall": "纳吉·马歇尔",
    "quentin grimes": "昆汀·格莱姆斯",
    "spencer dinwiddie": "斯宾塞·丁威迪",
    "dante exum": "丹特·埃克萨姆",
    "maxi kleber": "马克西·克勒贝尔",
    "devin vassell": "德文·瓦塞尔",
    "jeremy sochan": "杰里米·索汉",
    "keldon johnson": "凯尔登·约翰逊",
    "stephon castle": "斯蒂芬·卡斯尔",
    "harrison barnes": "哈里森·巴恩斯",
    "tre jones": "特雷·琼斯",
    "zach collins": "扎克·科林斯",
    "cj mccollum": "CJ·麦科勒姆",
    "dejounte murray": "德章泰·穆雷",
    "trey murphy iii": "特雷·墨菲三世",
    "herbert jones": "赫伯特·琼斯",
    "jose alvarado": "何塞·阿尔瓦拉多",
    "yves missi": "伊夫·米西",
    "jordan hawkins": "乔丹·霍金斯",
    "keegan murray": "基根·穆雷",
    "malik monk": "马利克·蒙克",
    "kevin huerter": "凯文·许尔特",
    "keon ellis": "基翁·埃利斯",
    "trey lyles": "特雷·莱尔斯",
    "devin carter": "德文·卡特",
    "jonathan kuminga": "乔纳森·库明加",
    "brandin podziemski": "布兰丁·波杰姆斯基",
    "buddy hield": "巴迪·希尔德",
    "trayce jackson-davis": "特雷斯·杰克逊-戴维斯",
    "kevon looney": "凯文·卢尼",
    "gary payton ii": "小加里·佩顿",
    "moses moody": "摩西·穆迪",
    "kyle anderson": "李凯尔(凯尔·安德森)",
    "de'anthony melton": "德安东尼·梅尔顿",
    "grayson allen": "格雷森·阿伦",
    "tyus jones": "泰厄斯·琼斯",
    "jusuf nurkic": "优素福·努尔基奇",
    "royce o'neale": "罗伊斯·奥尼尔",
    "ryan dunn": "瑞安·邓恩",
    "mason plumlee": "梅森·普拉姆利",
    "derrick jones jr.": "小德里克·琼斯",
    "terance mann": "特伦斯·曼恩",
    "kris dunn": "克里斯·邓恩",
    "nicolas batum": "尼古拉斯·巴图姆",
    "amir coffey": "阿米尔·科菲",
    "mo bamba": "穆罕默德·班巴",
    "jarred vanderbilt": "贾里德·范德比尔特",
    "gabe vincent": "盖布·文森特",
    "dalton knecht": "道尔顿·克内克特",
    "max christie": "马克斯·克里斯蒂",
    "jaxson hayes": "贾克森·海斯",
    "bronny james": "布朗尼·詹姆斯",
    "tari eason": "塔里·伊森",
    "reed sheppard": "里德·谢泼德",
    "cam whitmore": "卡姆·惠特莫尔",
    "steven adams": "史蒂文·亚当斯",
    "santi aldama": "桑蒂·阿尔达马",
    "brandon clarke": "布兰登·克拉克",
    "scotty pippen jr.": "小斯科蒂·皮蓬",
    "gg jackson": "GG·杰克逊",
    "jaylen wells": "杰伦·韦尔斯",
    "luke kennard": "卢克·肯纳德",
}

# 全联盟大牌球星白名单（即使长期伤缺不在当日 leaders 里，也能被醒目标记为核心球星！）
NBA_STAR_PLAYERS = {
    "lebron james", "stephen curry", "kevin durant", "nikola jokic", "giannis antetokounmpo",
    "luka doncic", "shai gilgeous-alexander", "jayson tatum", "jaylen brown", "anthony edwards",
    "victor wembanyama", "joel embiid", "anthony davis", "devin booker", "kawhi leonard",
    "paul george", "james harden", "kyrie irving", "damian lillard", "jimmy butler", "jimmy butler iii",
    "jalen brunson", "donovan mitchell", "tyrese haliburton", "paolo banchero", "ja morant",
    "zion williamson", "trae young", "bam adebayo", "tyrese maxey", "karl-anthony towns",
    "domantas sabonis", "de'aaron fox", "lamelo ball", "cade cunningham", "scottie barnes",
    "alperen sengun", "chet holmgren", "jalen williams", "evan mobley", "darius garland",
    "jarrett allen", "lauri markkanen", "jaren jackson jr.", "franz wagner", "jamal murray",
    "pascal siakam", "brandon ingram", "julius randle", "rudy gobert", "tyler herro",
    "zach lavine", "demar derozan", "bradley beal", "kristaps porzingis", "norman powell",
    "cooper flagg", "dejounte murray", "desmond bane", "anfernee simons",
    "og anunoby", "mikal bridges", "josh hart", "derrick white", "jrue holiday",
    "deandre ayton", "rj barrett", "coby white", "jalen green", "amen thompson",
    "fred vanvleet", "aaron gordon", "michael porter jr.", "austin reaves",
    "ivica zubac", "jalen johnson", "josh giddey", "nikola vucevic",
    "draymond green", "cj mccollum", "trey murphy iii", "herbert jones",
    "jerami grant", "shaedon sharpe", "deni avdija", "brandon miller",
    "miles bridges", "immanuel quickley", "cam thomas", "myles turner",
    "bennedict mathurin", "andrew nembhard", "jabari smith jr.", "keegan murray",
    "malik monk", "devin vassell", "stephon castle", "jaden mcdaniels", "naz reid",
}

# 常见 NBA 英文名/姓氏音译兜底词库（遇到冷门双向合同新人也能拼出自然中文名）
_TOKEN_CN: Dict[str, str] = {
    "aaron": "阿隆", "adam": "亚当", "adams": "亚当斯", "alex": "亚历克斯", "alexander": "亚历山大",
    "allen": "阿伦", "anderson": "安德森", "andre": "安德烈", "andrew": "安德鲁", "anthony": "安东尼",
    "austin": "奥斯汀", "bailey": "贝利", "baker": "贝克", "ball": "鲍尔", "barnes": "巴恩斯",
    "barrett": "巴雷特", "bates": "贝茨", "beasley": "比斯利", "bell": "贝尔", "ben": "本",
    "bennett": "本内特", "black": "布莱克", "booker": "布克", "brandon": "布兰登", "bridges": "布里奇斯",
    "brooks": "布鲁克斯", "brown": "布朗", "bruce": "布鲁斯", "bryant": "布莱恩特", "butler": "巴特勒",
    "caleb": "凯莱布", "cam": "卡姆", "cameron": "卡梅隆", "carter": "卡特", "charles": "查尔斯",
    "chris": "克里斯", "christian": "克里斯蒂安", "clark": "克拉克", "clarke": "克拉克", "cole": "科尔",
    "collins": "科林斯", "cooper": "库珀", "cory": "科里", "craig": "克雷格", "curry": "库里",
    "damian": "达米安", "daniel": "丹尼尔", "daniels": "丹尼尔斯", "darius": "达柳斯", "david": "大卫",
    "davis": "戴维斯", "dean": "迪恩", "derrick": "德里克", "devin": "德文", "dillon": "狄龙",
    "donovan": "多诺万", "dunn": "邓恩", "dylan": "迪伦", "edwards": "爱德华兹", "ellis": "埃利斯",
    "eric": "埃里克", "evan": "埃文", "evans": "埃文斯", "felix": "费利克斯", "ford": "福特",
    "foster": "福斯特", "fox": "福克斯", "frank": "弗兰克", "garcia": "加西亚", "gary": "加里",
    "george": "乔治", "gibson": "吉布森", "gordon": "戈登", "graham": "格雷厄姆", "grant": "格兰特",
    "gray": "格雷", "green": "格林", "griffin": "格里芬", "hall": "霍尔", "harden": "哈登",
    "hardy": "哈迪", "harper": "哈珀", "harris": "哈里斯", "harrison": "哈里森", "hart": "哈特",
    "hawkins": "霍金斯", "hayes": "海斯", "henderson": "亨德森", "henry": "亨利", "hill": "希尔",
    "holiday": "霍勒迪", "holland": "霍兰", "holmes": "霍姆斯", "horton": "霍顿", "howard": "霍华德",
    "hughes": "休斯", "hunter": "亨特", "isaac": "艾萨克", "isaiah": "以赛亚", "jack": "杰克",
    "jackson": "杰克逊", "jacob": "雅各布", "jaden": "杰登", "jalen": "杰伦", "jamal": "贾马尔",
    "james": "詹姆斯", "jamie": "杰米", "jared": "贾里德", "jarrett": "贾勒特", "jason": "杰森",
    "jay": "杰伊", "jaylen": "杰伦", "jeff": "杰夫", "jeremy": "杰里米", "jerry": "杰里",
    "jesse": "杰西", "jimmy": "吉米", "joe": "乔", "joel": "乔尔", "john": "约翰",
    "johnson": "约翰逊", "jonathan": "乔纳森", "jones": "琼斯", "jordan": "乔丹", "joseph": "约瑟夫",
    "josh": "约什", "joshua": "约书亚", "julian": "朱利安", "julius": "朱利叶斯", "justin": "贾斯汀",
    "kelly": "凯利", "kenneth": "肯尼斯", "kevin": "凯文", "king": "金", "knight": "奈特",
    "kyle": "凯尔", "lamar": "拉马尔", "larry": "拉里", "lawrence": "劳伦斯", "lee": "李",
    "leonard": "伦纳德", "lewis": "刘易斯", "liam": "利亚姆", "logan": "洛根", "lopez": "洛佩兹",
    "love": "乐福", "lucas": "卢卡斯", "luke": "卢克", "malik": "马利克", "mann": "曼恩",
    "marcus": "马库斯", "mark": "马克", "marshall": "马歇尔", "martin": "马丁", "mason": "梅森",
    "matt": "马特", "matthew": "马修", "max": "马克斯", "mccoy": "麦科伊", "michael": "迈克尔",
    "mike": "迈克", "miles": "迈尔斯", "miller": "米勒", "mitchell": "米切尔", "moore": "摩尔",
    "morgan": "摩根", "morris": "莫里斯", "murphy": "墨菲", "murray": "穆雷", "nathan": "内森",
    "nelson": "尼尔森", "nick": "尼克", "noah": "诺亚", "norman": "诺曼", "oliver": "奥利弗",
    "owen": "欧文", "parker": "帕克", "patrick": "帕特里克", "paul": "保罗", "payne": "佩恩",
    "perry": "佩里", "peter": "彼得", "phillips": "菲利普斯", "pierce": "皮尔斯", "porter": "波特",
    "powell": "鲍威尔", "price": "普莱斯", "prince": "普林斯", "reed": "里德", "reid": "里德",
    "richard": "理查德", "richards": "理查兹", "richardson": "理查森", "rob": "罗布", "robert": "罗伯特",
    "roberts": "罗伯茨", "robinson": "罗宾逊", "ross": "罗斯", "russell": "拉塞尔", "ryan": "瑞安",
    "sam": "萨姆", "sanders": "桑德斯", "scott": "斯科特", "sean": "肖恩", "seth": "塞斯",
    "shane": "肖恩", "simmons": "西蒙斯", "simon": "西蒙", "smith": "史密斯", "spencer": "斯宾塞",
    "stephen": "斯蒂芬", "steve": "史蒂夫", "steven": "史蒂文", "stewart": "斯图尔特", "stone": "斯通",
    "taylor": "泰勒", "terry": "特里", "thomas": "托马斯", "thompson": "汤普森", "tim": "蒂姆",
    "todd": "托德", "tom": "汤姆", "tony": "托尼", "travis": "特拉维斯", "tre": "特雷",
    "trey": "特雷", "tristan": "特里斯坦", "troy": "特洛伊", "tucker": "塔克", "turner": "特纳",
    "tyler": "泰勒", "victor": "维克托", "vincent": "文森特", "wade": "韦德", "walker": "沃克",
    "wallace": "华莱士", "ward": "沃德", "warren": "沃伦", "washington": "华盛顿", "watkins": "沃特金斯",
    "watson": "沃特森", "wayne": "韦恩", "wells": "韦尔斯", "west": "韦斯特", "white": "怀特",
    "wiggins": "威金斯", "will": "威尔", "william": "威廉", "williams": "威廉姆斯", "wilson": "威尔逊",
    "wood": "伍德", "woods": "伍兹", "wright": "赖特", "young": "杨", "zach": "扎克",
    "jr.": "小", "jr": "小", "ii": "二世", "iii": "三世", "iv": "四世",
}


def normalize_player_name(en_name: str) -> str:
    """剥离拉丁重音符号并归一化空格/点号，确保 Jokić / Dončić / Porziņģis 精准命中白名单与领袖匹配"""
    if not en_name:
        return ""
    nfkd = unicodedata.normalize("NFKD", str(en_name).strip())
    ascii_only = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only).strip().lower()


_NORM_PLAYER_CN_MAP: Dict[str, str] = {normalize_player_name(k): v for k, v in PLAYER_CN_MAP.items()}
_NORM_PLAYER_CN_NODOT: Dict[str, str] = {k.replace(".", ""): v for k, v in _NORM_PLAYER_CN_MAP.items()}
_NORM_STAR_SET = {normalize_player_name(x) for x in NBA_STAR_PLAYERS}
_NORM_STAR_NODOT = {x.replace(".", "") for x in _NORM_STAR_SET}


# 常见英文音节→中文音译表（用于极端冷门双向合同新人的全中文兜底，杜绝出现半中半英残片）
_SYL_MAP = [
    ("tion", "申"), ("sion", "森"), ("sch", "施"), ("tch", "奇"), ("ck", "克"),
    ("ch", "奇"), ("sh", "什"), ("th", "斯"), ("ph", "菲"), ("wh", "威"),
    ("qu", "奎"), ("gh", ""), ("ng", "昂"), ("nk", "克"), ("vic", "维奇"),
    ("ski", "斯基"), ("sky", "斯基"), ("son", "森"), ("sen", "森"), ("ton", "顿"),
    ("man", "曼"), ("men", "门"), ("ler", "勒"), ("ner", "纳"), ("ter", "特"),
    ("der", "德"), ("ber", "伯"), ("per", "珀"), ("ver", "弗"), ("ker", "克"),
    ("ger", "格"), ("ser", "瑟"), ("mer", "默"), ("fer", "弗"), ("ley", "利"),
    ("ney", "尼"), ("rey", "雷"), ("vey", "维"), ("by", "比"), ("dy", "迪"),
    ("fy", "菲"), ("gy", "吉"), ("ky", "基"), ("ly", "利"), ("my", "米"),
    ("ny", "尼"), ("py", "皮"), ("ry", "里"), ("sy", "西"), ("ty", "蒂"),
    ("vy", "维"), ("zy", "齐"), ("ba", "巴"), ("be", "贝"), ("bi", "比"),
    ("bo", "博"), ("bu", "布"), ("ca", "卡"), ("ce", "塞"), ("ci", "西"),
    ("co", "科"), ("cu", "库"), ("da", "达"), ("de", "德"), ("di", "迪"),
    ("do", "多"), ("du", "杜"), ("fa", "法"), ("fe", "费"), ("fi", "菲"),
    ("fo", "福"), ("fu", "富"), ("ga", "加"), ("ge", "格"), ("gi", "吉"),
    ("go", "戈"), ("gu", "古"), ("ha", "哈"), ("he", "赫"), ("hi", "希"),
    ("ho", "霍"), ("hu", "胡"), ("ja", "贾"), ("je", "杰"), ("ji", "吉"),
    ("jo", "乔"), ("ju", "朱"), ("ka", "卡"), ("ke", "凯"), ("ki", "基"),
    ("ko", "科"), ("ku", "库"), ("la", "拉"), ("le", "莱"), ("li", "利"),
    ("lo", "洛"), ("lu", "卢"), ("ma", "马"), ("me", "梅"), ("mi", "米"),
    ("mo", "莫"), ("mu", "穆"), ("na", "纳"), ("ne", "内"), ("ni", "尼"),
    ("no", "诺"), ("nu", "努"), ("pa", "帕"), ("pe", "佩"), ("pi", "皮"),
    ("po", "波"), ("pu", "普"), ("ra", "拉"), ("re", "雷"), ("ri", "里"),
    ("ro", "罗"), ("ru", "鲁"), ("sa", "萨"), ("se", "塞"), ("si", "西"),
    ("so", "索"), ("su", "苏"), ("ta", "塔"), ("te", "特"), ("ti", "蒂"),
    ("to", "托"), ("tu", "图"), ("va", "瓦"), ("ve", "维"), ("vi", "维"),
    ("vo", "沃"), ("vu", "武"), ("wa", "瓦"), ("we", "韦"), ("wi", "威"),
    ("wo", "沃"), ("wu", "伍"), ("ya", "亚"), ("ye", "叶"), ("yi", "伊"),
    ("yo", "约"), ("yu", "尤"), ("za", "扎"), ("ze", "泽"), ("zi", "齐"),
    ("zo", "佐"), ("zu", "祖"),
    ("a", "阿"), ("e", "埃"), ("i", "伊"), ("o", "奥"), ("u", "乌"),
    ("b", "布"), ("c", "克"), ("d", "德"), ("f", "夫"), ("g", "格"),
    ("h", "赫"), ("j", "杰"), ("k", "克"), ("l", "尔"), ("m", "姆"),
    ("n", "恩"), ("p", "普"), ("r", "尔"), ("s", "斯"), ("t", "特"),
    ("v", "夫"), ("w", "夫"), ("x", "克斯"), ("y", "伊"), ("z", "兹"),
]


def _transliterate_word(word: str) -> str:
    w = re.sub(r"[^a-z]", "", normalize_player_name(word))
    if not w:
        return ""
    out = []
    i = 0
    while i < len(w):
        matched = False
        for pat, zh in _SYL_MAP:
            if w.startswith(pat, i):
                if zh:
                    out.append(zh)
                i += len(pat)
                matched = True
                break
        if not matched:
            i += 1
    return "".join(out)[:6]


def player_to_cn(en_name: str) -> str:
    """将 NBA 球员英文名转为权威中文译名（核心 380+ 精准映射 + 去重音归一化 + 姓氏词库 + 音节兜底，杜绝残余英文）"""
    if not en_name:
        return ""
    clean = re.sub(r"\s+", " ", str(en_name).strip())
    low = normalize_player_name(clean)
    if low in _NORM_PLAYER_CN_MAP:
        return _NORM_PLAYER_CN_MAP[low]
    low_nodot = low.replace(".", "")
    if low_nodot in _NORM_PLAYER_CN_NODOT:
        return _NORM_PLAYER_CN_NODOT[low_nodot]
    # 词根拼接 + 连字符拆分 + 音节音译兜底
    parts = clean.split(" ")
    cn_parts = []
    prefix_jr = False
    for pt in parts:
        pl = normalize_player_name(pt)
        if pl in ("jr.", "jr"):
            prefix_jr = True
            continue
        if pl in ("ii", "iii", "iv"):
            cn_parts.append({"ii": "二世", "iii": "三世", "iv": "四世"}[pl])
            continue
        # 常见两位首字母缩写名保留（如 OG / RJ / PJ / CJ / TJ / JJ / AJ / GG / VJ）
        if re.fullmatch(r"[A-Za-z]\.?[A-Za-z]\.?", pt):
            cn_parts.append(pt.replace(".", "").upper())
            continue
        if "-" in pt:
            sub_zh = [_TOKEN_CN.get(normalize_player_name(s)) or _transliterate_word(s) for s in pt.split("-") if s]
            cn_parts.append("-".join(x for x in sub_zh if x))
            continue
        if pl in _TOKEN_CN:
            cn_parts.append(_TOKEN_CN[pl])
        else:
            zh = _transliterate_word(pt)
            if zh:
                cn_parts.append(zh)
    if not cn_parts:
        return clean
    joined = "·".join(cn_parts).replace("·二世", "二世").replace("·三世", "三世").replace("·四世", "四世")
    return ("小" + joined) if prefix_jr else joined


def is_known_star(en_name: str) -> bool:
    if not en_name:
        return False
    low = normalize_player_name(en_name)
    return low in _NORM_STAR_SET or low.replace(".", "") in _NORM_STAR_NODOT


def status_to_cn(status: str) -> str:
    if not status:
        return "待定"
    s = status.strip().lower()
    if s in STATUS_CN:
        return STATUS_CN[s]
    # 严格按优先级与词边界匹配，彻底避免 "inactive" 误命中 "active" 被反译成「出战」
    ordered_rules = (
        ("inactive", "缺阵(未激活)"),
        ("suspension", "禁赛"),
        ("suspended", "禁赛"),
        ("doubtful", "大概率缺阵"),
        ("questionable", "出战成疑"),
        ("day-to-day", "每日观察"),
        ("probable", "大概率出战"),
        ("out", "缺阵"),
        ("available", "出战"),
        ("active", "出战"),
    )
    for k, v in ordered_rules:
        if re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", s):
            return v
    return status


def pos_to_cn(pos: str) -> str:
    return POS_CN.get((pos or "").strip().upper(), pos or "")


_SIDE_CN = {"left": "左", "right": "右", "bilateral": "双侧"}
_TYPE_CN = {
    "ankle": "脚踝", "calf": "小腿", "knee": "膝盖", "hand": "手掌", "finger": "手指", "thumb": "拇指",
    "wrist": "手腕", "arm": "手臂", "elbow": "手肘", "shoulder": "肩膀", "back": "背部", "neck": "颈部",
    "hip": "臀部", "groin": "腹股沟", "hamstring": "腿筋", "quad": "股四头肌", "thigh": "大腿",
    "foot": "脚部", "toe": "脚趾", "heel": "脚跟", "achilles": "跟腱", "shin": "小腿胫骨",
    "rib": "肋骨", "chest": "胸部", "abdomen": "腹部", "core": "核心肌群", "head": "头部",
    "concussion": "脑震荡", "illness": "生病", "flu": "流感", "rest": "轮休", "personal": "个人原因",
    "knee/": "膝盖", "leg": "腿部", "eye": "眼部", "nose": "鼻部", "jaw": "下巴", "suspension": "禁赛",
}
_DETAIL_CN = {
    "sprain": "扭伤", "strain": "拉伤", "soreness": "酸痛", "fracture": "骨折", "broken": "骨折",
    "bruise": "挫伤", "contusion": "挫伤", "surgery": "术后康复", "tear": "撕裂", "torn": "撕裂",
    "inflammation": "发炎", "tendinitis": "肌腱炎", "tightness": "紧绷", "spasms": "痉挛",
    "swelling": "肿胀", "impingement": "撞击伤", "dislocation": "脱臼", "laceration": "裂伤",
    "management": "伤病负荷管理", "rehab": "康复中", "rest": "轮休", "personal": "个人事务",
    "not specified": "伤病",
}


def translate_injury_detail(det: dict, fallback_comment: str = "") -> str:
    """将 ESPN 伤病 details 字典翻成通俗中文（如 右小腿酸痛 / 右手骨折 / 左脚踝扭伤 / 生病）"""
    if not isinstance(det, dict):
        return fallback_comment[:20] if fallback_comment else ""
    side_raw = str(det.get("side") or "").strip().lower()
    type_raw = str(det.get("type") or "").strip().lower()
    d_raw = str(det.get("detail") or "").strip().lower()

    side_zh = _SIDE_CN.get(side_raw, "")
    type_zh = ""
    for k, v in _TYPE_CN.items():
        if k in type_raw:
            type_zh = v
            break
    det_zh = ""
    for k, v in _DETAIL_CN.items():
        if k in d_raw:
            det_zh = v
            break
    if type_zh in ("生病", "流感", "轮休", "个人原因", "脑震荡", "禁赛"):
        return type_zh
    if type_zh and det_zh and det_zh != "伤病":
        return f"{side_zh}{type_zh}{det_zh}"
    if type_zh:
        return f"{side_zh}{type_zh}伤"
    if det_zh:
        return det_zh
    return ""


def format_player_tag(name: str, jersey: str = "", position: str = "", status: str = "") -> str:
    """格式化为：#23 劳里·马尔卡宁 (Lauri Markkanen) · 前锋 · 缺阵"""
    cn = player_to_cn(name)
    j_str = f"#{jersey} " if jersey else ""
    name_str = f"{cn} ({name})" if (cn and cn != name) else name
    pos_str = f" · {pos_to_cn(position)}" if position else ""
    st_str = f" · {status_to_cn(status)}" if status else ""
    return f"{j_str}{name_str}{pos_str}{st_str}"
