"""어디남나 계산 로직. 산수는 전부 여기서 하고, LLM은 결과 글을 그대로 옮긴다.

규칙 정본: 기획 문서 「계산 규칙」(비공개 저장소에서 관리)
결정 반영: 결정로그 13번(실제 시급, 예시, 역산 3줄), 14번(업종 분기 없음, 매출 범위는 낮은 쪽),
15번(첫 답은 짧게, 빠진 비용 먼저 묻기, 이어서 말하기), 16번(현장 말투 읽기, 판정 보류, 남는 돈만 말해도 계산).
같은 입력이면 같은 출력이 나와야 한다. 시각·난수·외부 호출을 쓰지 않는다.
금액은 원 단위 정수, 나눗셈과 환산은 Fraction으로 정확히 한 뒤 반올림한다(0.5는 0에서 먼 쪽).
"""

from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction

MIN_WAGE_2026 = 10320  # 고용노동부고시 제2025-47호, 적용 2026.1.1~2026.12.31
MIN_WAGE_SOURCE = "2026년 최저시급 10,320원(고용노동부고시 제2025-47호)"
GOOD_PCT = Decimal("15")  # 서비스 기본 기준, 업계 기준 아님
BIG_SHARE_PCT = Decimal("20")
TIME_VALUE = "내 시간 값"
WEEKS_PER_MONTH = Fraction(869, 200)  # 한 달 4.345주(365일 ÷ 7일 ÷ 12달)
EVERYDAY_DAYS = Fraction(152, 5)  # 쉬는 날 없이 매일이면 한 달 30.4일(365일 ÷ 12달)
DEFAULT_WEEK_DAYS = 6  # 쉬는 날을 모르면 주 6일로 본다
IMPLIED_COST = "남는 돈을 뺀 나머지 비용"

CHECKLISTS: dict[str, list[str]] = {
    "온라인 판매": ["매입·제작 원가", "플랫폼 수수료", "포장·배송", "광고비", "반품·교환"],
    "동네 가게·카페·음식점": [
        "식재료·원재료", "직원·알바 인건비", "임대료(월세)", "공과금",
        "카드·결제 수수료", "포장·소모품", "폐기", "광고·홍보",
    ],
    "공방·핸드메이드": [
        "재료비", "포장·배송", "플랫폼·마켓 수수료", "공구·소모품 나눔",
        "부스·행사비", "광고", "폐기·불량",
    ],
    "매장형 서비스(미용·학원·운동)": [
        "재료·약제·교재", "직원·강사 인건비", "임대료(월세)", "공과금", "카드·예약 수수료", "광고·홍보",
    ],
    "강의·서비스·프리랜서": [
        "플랫폼·중개 수수료", "장소·장비 대여", "자료·도구", "이동비", "광고·홍보",
    ],
    "일반 소매·편의점": [
        "상품 매입", "직원·알바 인건비", "임대료(월세)", "공과금",
        "카드·결제 수수료", "광고·홍보", "재고 손실",
    ],
    "무인·공간 대여": [
        "임대료(월세)", "전기·냉난방 공과금", "청소·관리 인건비", "기계 렌탈·수리",
        "소모품·비품 교체", "카드·결제 수수료", "예약 플랫폼 수수료", "광고·홍보",
    ],
}
DEFAULT_CHECKLIST = ["재료·상품 원가", "직원·알바 인건비", "임대료", "카드·결제 수수료"]

# 위에서부터 먼저 맞는 업종을 쓴다. 배달 앱 낱말은 온라인 판매(쿠팡)보다 먼저 본다.
INDUSTRY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("공방·핸드메이드", ("공방", "핸드메이드", "수공예", "플리마켓", "공예")),
    ("무인·공간 대여", (
        "파티룸", "스터디카페", "코인노래", "노래방", "PC방", "피씨방", "무인카페", "키즈룸", "키즈카페",
        "공유오피스", "연습실", "숙박", "펜션", "모텔", "게스트하우스", "에어비앤비", "빨래방", "코인세탁", "셀프세탁",
        "무인 카페", "무인매장", "무인 매장",
    )),
    ("매장형 서비스(미용·학원·운동)", (
        "미용", "헤어", "네일", "피부", "왁싱", "속눈썹", "메이크업", "에스테틱", "마사지", "헬스", "필라테스", "요가",
        "PT샵", "pt샵", "학원", "교습", "공부방", "태권도", "피아노", "세탁소", "사진관",
    )),
    ("강의·서비스·프리랜서", (
        "강의", "강사", "프리랜서", "서비스", "컨설팅", "레슨", "과외", "디자인", "코칭", "사진", "촬영", "세탁", "수리", "시공",
    )),
    ("동네 가게·카페·음식점", ("배달", "배민", "쿠팡이츠", "요기요")),
    ("온라인 판매", (
        "온라인", "스마트스토어", "쿠팡", "쇼핑몰", "셀러", "통신판매", "오픈마켓", "위탁", "구매대행",
        "11번가", "지마켓", "G마켓", "옥션", "에이블리", "지그재그", "자사몰", "카페24", "라이브커머스", "인터넷판매",
    )),
    ("일반 소매·편의점", (
        "편의점", "휴대폰", "핸드폰", "폰매장", "마트", "슈퍼", "문구", "꽃집", "화원", "옷가게", "의류", "잡화",
        "소품", "무인점포", "아이스크림", "반찬가게", "정육점", "과일", "약국", "리퍼브", "반품샵", "판매점",
    )),
    ("동네 가게·카페·음식점", (
        "카페", "커피", "식당", "음식", "베이커리", "빵", "제과", "디저트", "치킨", "분식", "김밥", "떡볶이",
        "국밥", "한식", "중식", "일식", "양식", "고깃집", "고기", "삼겹", "횟집", "국수", "찌개", "백반", "도시락",
        "피자", "버거", "족발", "보쌈", "찜닭", "닭", "마라", "샤브", "돈까스", "돈가스", "주점", "술집", "호프",
        "포차", "이자카야", "밥집", "푸드트럭", "노점", "호떡", "요거트", "탕",
    )),
]

# 비용 이름에 들어 있는 낱말 → 이번 달 점검 문장. 위에서부터 먼저 맞는 것을 쓴다.
CHECK_HINTS: list[tuple[tuple[str, ...], str]] = [
    (("가죽", "원단", "흙", "유약", "왁스", "원석", "비즈", "목재", "원사"), "작품 하나에 드는 재료비를 따져 판매가와 맞춰 보고, 남는 재료가 많은 것부터 사는 양을 줄여 보세요."),
    (("식재료", "원재료", "재료", "식자재", "자재"), "주 단위로 재료를 사고, 남아서 버린 양을 일주일만 적어 보세요."),
    (("폐기", "불량"), "버린 품목을 일주일만 적어 보고, 많이 버린 것부터 준비량을 줄여 보세요."),
    (("원가", "매입", "사입"), "많이 팔린 상품 세 개의 개당 원가와 판매가를 다시 맞춰 보세요."),
    (("광고", "홍보"), "광고비를 쓴 날과 안 쓴 날의 주문 수를 비교해, 효과 없는 광고부터 멈춰 보세요."),
    (("본사", "가맹", "로열티"), "가맹 계약서에서 본사 몫을 매출과 매출총이익 중 어디에 매기는지 다시 확인해 보세요."),
    (("수수료",), "판매 채널별 수수료율을 확인하고, 수수료가 낮은 채널 비중을 늘릴 수 있는지 보세요."),
    (("배송", "포장"), "주문 한 건당 포장·배송비를 계산해, 묶음 배송이나 무료배송 기준을 다시 보세요."),
    (("반품", "교환"), "반품 사유를 상위 세 개만 모아 상세페이지나 안내문에 먼저 적어 보세요."),
    (("인건비", "알바", "직원"), "손님이 적은 시간대의 근무 시간을 일주일만 기록해 보세요."),
    (("임대", "월세", "오피스", "사무실", "작업실"), "임대료는 바로 줄이기 어려우니, 매출 대비 비중만 매달 같은 칸에 적어 두세요."),
    (("장소", "대여", "부스", "행사", "자릿세", "자리세"), "회차당 장소·부스 비용과 그 회차 매출을 나란히 적어 보세요."),
]
DEFAULT_CHECK = "지난달 영수증을 이 항목만 따로 모아 금액이 맞는지 다시 확인해 보세요."

# 체크리스트 항목 → 사장님이 같은 비용을 부를 때 쓰는 말. 「혹시 이것도 나가요?」에서 이미 적은 항목을 빼는 데만 쓴다.
ITEM_ALIASES: dict[str, tuple[str, ...]] = {
    "식재료·원재료": ("재료", "식자재", "원두", "식료", "물류"),
    "직원·알바 인건비": ("인건비", "알바", "직원", "급여", "월급", "아르바이트", "파트"),
    "임대료(월세)": ("임대", "월세", "임차", "관리비", "렌트", "자리세", "자릿세"),
    "공과금": ("공과금", "전기", "수도", "가스", "관리비", "연료", "발전기"),
    "카드·결제 수수료": ("카드", "결제", "pg", "PG"),
    "포장·소모품": ("포장", "소모품", "용기", "컵", "봉투"),
    "폐기": ("폐기", "버린", "버림", "로스", "버려"),
    "광고·홍보": ("광고", "홍보", "마케팅"),
    "매입·제작 원가": ("원가", "매입", "사입", "제작", "상품", "도매"),
    "플랫폼 수수료": ("수수료", "플랫폼"),
    "포장·배송": ("포장", "배송", "택배"),
    "광고비": ("광고", "홍보", "마케팅"),
    "반품·교환": ("반품", "교환", "환불"),
    "재료비": ("재료",),
    "플랫폼·마켓 수수료": ("수수료", "플랫폼", "마켓"),
    "공구·소모품 나눔": ("공구", "소모품", "장비"),
    "부스·행사비": ("부스", "행사", "플리"),
    "광고": ("광고", "홍보", "마케팅"),
    "폐기·불량": ("폐기", "불량", "버린", "버림"),
    "플랫폼·중개 수수료": ("수수료", "플랫폼", "중개"),
    "장소·장비 대여": ("장소", "대여", "대관", "장비"),
    "자료·도구": ("자료", "도구", "교재"),
    "이동비": ("이동", "교통", "차비", "주유", "기름"),
    "상품 매입": ("매입", "상품", "사입", "원가", "도매", "물건"),
    "재고 손실": ("재고", "폐기", "손실", "로스", "분실", "도난"),
    "전기·냉난방 공과금": ("공과금", "전기", "냉난방", "난방", "냉방", "가스", "수도"),
    "청소·관리 인건비": ("청소", "인건비", "알바", "직원", "관리인"),
    "소모품·비품 교체": ("소모품", "비품", "교체"),
    "예약 플랫폼 수수료": ("예약", "플랫폼", "수수료"),
    "재료·상품 원가": ("재료", "원가", "매입", "사입", "상품", "식자재", "원두", "도매"),
    "임대료": ("임대", "월세", "임차", "렌트", "자리세", "자릿세"),
    "재료·약제·교재": ("재료", "약제", "교재", "시술", "소모품", "염색약", "펌제"),
    "직원·강사 인건비": ("인건비", "알바", "직원", "급여", "월급", "강사", "디자이너", "인센", "트레이너", "선생님", "아르바이트"),
    "카드·예약 수수료": ("카드", "결제", "예약", "수수료", "pg", "PG"),
    "기계 렌탈·수리": ("렌탈", "기계", "수리", "키오스크", "결제기", "세탁기", "건조기", "정수기"),
    "본사·가맹 수수료": ("본사", "가맹", "로열티", "프차"),
    "직원 4대보험·퇴직금 적립": ("4대보험", "사대보험", "퇴직금", "퇴직"),
    "배달앱 수수료": ("배민", "쿠팡이츠", "요기요", "중개", "배달앱", "배달수수료", "앱수수료"),
    "배달비(가게 부담)": ("배달비", "배달대행", "대행비", "라이더", "배달료", "가게부담", "배달팁"),
    "부가세 낼 몫": ("부가세", "부가가치세"),
    "종합소득세·건보료·국민연금 낼 몫": ("소득세", "종소세", "건보", "건강보험", "국민연금", "연금", "지방세"),
    "대출이자·보험·인터넷 같은 고정비": ("이자", "대출", "보험", "인터넷", "통신", "보안", "세스코", "방역", "캡스"),
    "세무 기장료": ("기장", "세무사", "세무", "회계"),
}
# 별칭은 걸리지만 다른 항목인 이름(「4대보험」의 「보험」은 고정비 보험이 아니다)
ITEM_EXCLUDES: dict[str, tuple[str, ...]] = {
    "대출이자·보험·인터넷 같은 고정비": ("4대보험", "사대보험", "퇴직", "건강보험", "고용보험", "산재보험"),
}

# 비용의 성격(costs의 kind). monthly만 달마다 나가는 비용으로 더하고, 나머지는 따로 다룬다(결정로그 17번).
KINDS = ("monthly", "one_time", "loan_principal", "deposit", "owner_pay")
# 남는 돈의 적자 표기: 앞에 붙은 빼기 부호(범위의 「300-400」은 아님)와 적자 낱말
NEG_SIGN = r"(?<![0-9.])[-−](?=\s*[0-9일이삼사오육륙칠팔구십백천])"
NEG_WORDS = ("마이너스", "적자", "손해", "손실", "까먹", "모자라")
NEG_STRIP = r"(마이너스|적자|손해|손실|까먹었|까먹|모자라)(났어요|났어|났고|났음|봤어요|봤어|었어요|어요|예요|이에요|에요|요|임|입니다)?"
NONE_WORDS = ("없음", "없어", "없다", "아니", "혼자", "단독", "안 함", "안함")
BAR_PCT = 5  # 꼼꼼 막대 한 칸 = 매출의 5%
TAX_ITEM = "세무 기장료"
FIXED_ITEM = "대출이자·보험·인터넷 같은 고정비"
THOROUGH_OFFER = "세금·보험·대출 원금·한 번에 낸 돈까지 항목별로 따져 보려면 「꼼꼼히」라고 해 주세요."
# 배달앱·오픈마켓 정산금처럼 매출로 말한 입금액에서 이미 빠진 비용. 0원으로 보고 판정 보류를 풀어 준다
DEDUCTED_WORDS = ("이미빠", "이미뺀", "이미뺐", "이미떼", "이미뗀", "이미차감", "이미반영", "이미공제", "자동으로빠", "정산때빠",
                  "떼고들어", "빠지고들어", "빼고들어", "떼고입금", "빠지고입금", "정산에포함", "이미포함", "빠져서들어", "정산에서빠",
                  "빠져서입금", "빠진채로들어", "빠진금액")
DEDUCTED_RE = re.compile("|".join(r"\s*".join(map(re.escape, w)) + "[가-힣]*" for w in DEDUCTED_WORDS))
# 정산금(입금액)에서 빠질 수 있는 비용 이름. 매출로 계산할 때 이 말이 없는 비용의 「이미 빠짐」은 남는 돈을 말하던 때의 표시로 본다
SETTLEMENT_WORDS = ("수수료", "정산", "플랫폼", "배달", "배민", "쿠팡", "요기요", "광고", "결제", "카드", "중개", "마켓", "스토어",
                    "쿠폰", "할인", "포인트", "반품", "PG", "원천", "징수", "3.3", "본사", "가맹", "로열티")
# 가맹점이면 본사가 정산금에서 상품 매입도 떼고 보낸다
FRANCHISE_SETTLEMENT_WORDS = ("매입", "상품", "물건", "발주")
HOURS_DAY_MAX = 16  # 하루 이보다 길게 일했다고 하면 사장님이 직접 일한 시간인지 확인을 부탁한다(판단 기준, 통계 아님)
SHORT_HOURS = 40  # 한 달 이보다 짧게 일했다고 하면 매장 밖에서 쓴 시간도 넣었는지 확인을 부탁한다(판단 기준, 통계 아님)
WAGE_HIGH_TIMES = 10  # 실제 시급이 최저시급의 이 배수를 넘으면 숫자에 0이 더 붙거나 빠지지 않았는지 확인을 부탁한다

# 현장 글 댓글이 많이 짚은 빠진 비용(2026-12-05 아프니까 사장이다 29개 글). 짚은 횟수 순.
STAFF_ITEM = "직원 4대보험·퇴직금 적립"
DELIVERY_ITEM = "배달앱 수수료"  # 배달하는 음식점의 주요 비용(없으면 판정 보류)
DELIVERY_COST_ITEM = "배달비(가게 부담)"
SET_ASIDE_ITEMS = ["부가세 낼 몫", "종합소득세·건보료·국민연금 낼 몫", "대출이자·보험·인터넷 같은 고정비"]

# 판정을 미룰지 보는 주요 비용 묶음
GROUP_WORDS: dict[str, tuple[str, ...]] = {
    "원가": ("재료", "식자재", "원두", "원재료", "식재료", "매입", "원가", "사입", "상품", "도매", "제작", "물류", "물건"),
    "임대료": ("임대", "월세", "임차", "렌트", "자리세", "자릿세"),
    "인건비": ("인건비", "알바", "직원", "급여", "월급", "아르바이트", "파트", "인력"),
    "플랫폼 수수료": ("수수료", "플랫폼", "중개"),
    "배달": ("배민", "쿠팡이츠", "요기요", "중개", "배달앱", "배달수수료", "앱수수료"),  # 배달비(라이더)만으로는 앱 수수료를 말한 게 아니다
    "재료": ("재료",),
}
REQUIRED: dict[str, list[tuple[str, str]]] = {
    "동네 가게·카페·음식점": [("원가", "식재료·원재료"), ("임대료", "임대료")],
    "온라인 판매": [("원가", "매입·제작 원가"), ("플랫폼 수수료", "플랫폼 수수료")],
    "공방·핸드메이드": [("재료", "재료비")],
    "매장형 서비스(미용·학원·운동)": [("임대료", "임대료")],
    "강의·서비스·프리랜서": [],
    "일반 소매·편의점": [("원가", "상품 매입"), ("임대료", "임대료")],
    "무인·공간 대여": [("임대료", "임대료")],
}
UNKNOWN_INDUSTRY_GROUPS = [("원가", "재료·상품 원가"), ("인건비", "인건비"), ("임대료", "임대료")]
DELIVERY_WORDS = ("배달", "배민", "쿠팡이츠", "요기요")
FRANCHISE_ITEM = "본사·가맹 수수료"
FRANCHISE_WORDS = ("편의점", "가맹", "프랜차이즈", "프차")

UNKNOWN_WORDS = ("모름", "몰라", "모르", "?", "미정")
# 금액을 모른다는 말(공백 뺀 글자에서 찾는다). 「계산해본 적 없어요」를 0원으로 읽지 않게 0원 낱말보다 먼저 본다
UNKNOWN_PHRASES = ("기억안", "기억이안", "글쎄", "계산해본적", "계산해본일", "정해진게없", "정해진건없", "따져본적", "확인해봐야", "봐야알",
                   "안해봤", "안봤", "안세어", "안세봤", "안나왔", "안적어", "가알아", "이알아", "가알고", "이알고")
# 값 전체가 이 말이면 0원(「없어」가 들어 있어도 다른 말이 있으면 0원으로 보지 않는다)
ZERO_FULL = re.compile(r"(?:거의|딱히|따로|지난달은|이번달은|이번엔|요즘은?)?(?:0|영|0원|0만|0만원|없음|없어|없어요|없습니다|없고|없다|없음요|"
                       r"안씀|안써|안써요|안나가|안나가요|안나감|안들어|안들어요|무료|공짜|해당없음|안함|안해요)[.!~]*")
ZERO_WORDS = ("없음", "없어", "안 씀", "안씀", "이번엔 0")  # 「0원」은 값 전체가 0일 때만(「4,800,000원」을 0으로 읽지 않게)
APPROX_WORDS = ("약", "대략", "쯤", "정도", "내외", "남짓", "가량", "안팎", "언저리", "이상", "이하", "미만", "넘게", "도 안", "도안")
NUM = r"[0-9]+(?:\.[0-9]+)?"
KNUM = "[0-9.일이삼사오육륙칠팔구십백천만억]+"
KDIG = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "륙": 6, "칠": 7, "팔": 8, "구": 9}
KSMALL = {"십": 10, "백": 100, "천": 1000}
KBIG = {"만": 10**4, "억": 10**8}


def rhu(x) -> int:
    """반올림(0.5는 0에서 먼 쪽). 나눗셈은 모두 Fraction으로 정확히 한다."""
    x = Fraction(x)
    a = abs(x)
    n = (a.numerator * 2 + a.denominator) // (a.denominator * 2)
    return n if x >= 0 else -n


def ceil_f(x) -> int:
    x = Fraction(x)
    return -((-x.numerator) // x.denominator)


def floor_f(x) -> int:
    x = Fraction(x)
    return x.numerator // x.denominator


def round1(x) -> Fraction:
    """소수 첫째 자리로 반올림한 Fraction."""
    return Fraction(rhu(Fraction(x) * 10), 10)


def tenths(t: int) -> Decimal:
    """정수 1/10 단위를 소수 첫째 자리 Decimal로. 예: -39 → -3.9, 0 → 0.0"""
    return Decimal(t).scaleb(-1)


def pct(n: int, base: int) -> Decimal:
    return tenths(rhu(Fraction(n * 1000, base)))


def grade(p: Decimal) -> str:
    if p < 0:
        return "적자"
    if p < GOOD_PCT:
        return "주의"
    return "양호"


def won(n: int) -> str:
    return f"{n:,}원"


def josa(word: str, with_final: str, without_final: str) -> str:
    """앞말 끝 글자의 받침에 맞춰 조사를 붙인다(은/는, 이/가). 한글이 아니면 받침이 있는 쪽을 쓴다."""
    ch = word.rstrip()[-1:] if word.strip() else ""
    if "가" <= ch <= "힣":
        return word + (with_final if (ord(ch) - 0xAC00) % 28 else without_final)
    return word + with_final


def dec_str(x) -> str:
    """유한소수는 끝자리 0 없이 그대로, 끝나지 않는 소수는 소수 첫째 자리로 반올림해 쓴다."""
    x = Fraction(x)
    d = x.denominator
    while d % 2 == 0:
        d //= 2
    while d % 5 == 0:
        d //= 5
    if d != 1:
        x = round1(x)
    sign = "-" if x < 0 else ""
    x = abs(x)
    ip = x.numerator // x.denominator
    frac = x - ip
    digits = ""
    while frac:
        frac *= 10
        dgt = frac.numerator // frac.denominator
        digits += str(dgt)
        frac -= dgt
    return sign + str(ip) + ("." + digits if digits else "")


def korean_number(t: str) -> Fraction | None:
    """「1200」, 「12.5만」, 「1억2천만」, 「천오백」, 「백이십」, 「3천」을 읽는다(공백·쉼표는 미리 뺀다).
    「1억2천」처럼 억 뒤에 만이 없으면 남은 수를 만 단위로 읽는다(1억 2천만)."""
    if not t or not re.fullmatch(KNUM, t):
        return None
    if re.fullmatch(NUM, t):
        return Fraction(t)
    total = Fraction(0)
    section = Fraction(0)
    num = None
    last_big = ""
    i = 0
    while i < len(t):
        ch = t[i]
        if ch.isdigit() or ch == ".":
            j = i
            while j < len(t) and (t[j].isdigit() or t[j] == "."):
                j += 1
            if num is not None or not re.fullmatch(NUM, t[i:j]):
                return None
            num = Fraction(t[i:j])
            i = j
            continue
        if ch in KDIG:
            if num is not None:
                return None
            num = Fraction(KDIG[ch])
        elif ch in KSMALL:
            section += (num if num is not None else 1) * KSMALL[ch]
            num = None
        elif ch in KBIG:
            if num is not None:
                section += num
            if section == 0:
                section = Fraction(1)
            total += section * KBIG[ch]
            section = Fraction(0)
            num = None
            last_big = ch
        i += 1
    if num is not None:
        section += num
    if last_big == "억" and section and "만" not in t[t.rfind("억"):]:
        section *= 10**4
    return total + section


def _scale_range(lo: str, hi: str) -> tuple[str, str]:
    """「3-400」은 300~400, 「2~30」은 20~30, 「4500~5000만」·「1~2천」은 단위를 앞에도 붙여 읽는다."""
    if re.fullmatch(r"[1-9]", lo):
        m = re.fullmatch(r"([1-9])(0+)([십백천만억]*)", hi)
        if m and int(m.group(1)) > int(lo):
            lo = lo + m.group(2)
    m = re.search(r"([십백천만억]+)$", hi)
    if m and not re.search(r"[십백천만억]", lo):
        lo = lo + m.group(1)
    return lo, hi


def _read_number_or_range(t: str, pick: str):
    """숫자 하나 또는 범위. 돌려주는 값: (값, 고른 쪽 원문, 범위였는지, 낮은 값, 높은 값) 또는 None."""
    m = re.fullmatch(f"({KNUM})(?:~|∼|〜|-|에서|부터)({KNUM})(?:까지|사이)?", t)
    if m:
        lo_s, hi_s = _scale_range(m.group(1), m.group(2))
        lo, hi = korean_number(lo_s), korean_number(hi_s)
        if lo is None or hi is None:
            return None
        if lo > hi:
            lo, hi, lo_s, hi_s = hi, lo, hi_s, lo_s
        return (lo, lo_s, True, lo, hi) if pick == "low" else (hi, hi_s, True, lo, hi)
    v = korean_number(t)
    if v is None:
        return None
    return v, t, False, v, v


def _clean(t: str) -> str:
    t = re.sub(r"(남아요|남음|남는다|남았어요|가져가요|가져감|벌어요|벌었어요|나와요|나옴|나왔어요|들어와요|돼요|되요|됩니다|되는것같아요|"
               r"것같아요|같아요|조금넘어요|좀넘어요|넘어요|좀안돼요|안돼요|가까이|언저리)$", "", t)
    t = re.sub(r"^(?:대충|대략|한|거의|약)(?=[0-9일이삼사오육륙칠팔구십백천])", "", t)
    t = re.sub(r"(매출|순수익|순이익|순익|순마진|마진|수익|남는돈|남은돈|평균|기준|합계|총|약|대략|쯤|정도|내외|남짓|가량|안팎|언저리|이상|이하|미만|넘게|도안|씩)", "", t)
    t = re.sub(r"(원|₩|KRW|krw)", "", t)
    t = re.sub(r"(이에요|이요|예요|에요|입니다|요)$", "", t)
    t = re.sub(r"(사이|까지)$", "", t)
    t = re.sub(r"(은|는|이|가|도)$", "", t) if re.search(r"[0-9만억천백원](은|는|이|가|도)$", t) else t
    t = re.sub(r"^[가-힣]+(?=[0-9])", "", t)  # 「세금240」, 「카드900」처럼 숫자 앞 이름은 뗀다(한글 수는 건드리지 않는다)
    return t


PRICE_WORDS = ("1인당", "한명당", "1명당", "인당", "명당", "건당", "개당", "회당", "번당", "수업당", "레슨당", "타임당", "시간당",
               "장당", "박스당", "판당", "그릇당", "잔당", "콜당", "주문당", "시급", "일당")
PER_PERSON = ("1인당", "한명당", "1명당", "인당", "명당")
COUNT_UNIT = r"(건|개|회|번|시간|타임|장|박스|판|그릇|잔|콜|주문|수업|레슨)"
NATIVE_COUNT = {"한": 1, "두": 2, "세": 3, "석": 3, "네": 4, "넉": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}


def _price_value(txt: str, per_person: bool):
    """단가 글자(3300원, 3.5만, 11000, 250)를 원으로. 사람당 월급처럼 「만」 없이 적은 작은 수는 만 원으로 본다."""
    core = re.sub(r"원$", "", txt)
    v = korean_number(core)
    if v is None:
        return None
    if per_person and not re.search(r"[만억천백원]", txt) and v < 10_000:
        v *= 10_000
    return v


def _read_product(t: str):
    """단가 × 수량으로 말한 금액. t는 공백·쉼표를 뺀 글자.
    받는 표기: 건당 3300원 880건, 건당 1500 하루 40건, 시급 11000 하루 9시간 주7일, 시급 1만 주 20시간 2명,
    수업당 3.5만 90시간, 1인당 250 3명, 일당 10만 20일, 3300원씩 880건, 40만×25, 880건 × 3300원.
    돌려주는 값: (한 달 금액, 환산 설명, 「만」 없이 적은 곱이라 만 규칙을 더 볼지) 또는 None."""
    # 「하루 40 15일」, 「하루 평균 40만 원 장사한 날 15일」, 「하루 40 × 15일」: 하루 금액 × 장사한 날 수
    m = re.fullmatch(r"(?:매출)?(?:평균)?(?:하루|일평균|일매출)(?:매출|평균)*([0-9.]+(?:천|만)?)(만원|원)?(?:정도|쯤|가량|꼴)?\|?[×xX*✕]?"
                     r"(?:장사한날|장사날|장사일|영업한날|영업일|일한날|문연날)?(?:은|는|이|가|수)?\|?([0-9]+)일(?:정도|쯤|간|동안|뿐|만|장사|영업)?", t)
    if m:
        v = korean_number(m.group(1))
        if v is not None and v > 0:
            if m.group(2) == "만원" and not m.group(1).endswith("만"):
                v *= 10_000
            unitless = m.group(2) is None and not re.search(r"[만천]", m.group(1))
            n = Fraction(int(m.group(3)))
            how = f"하루 {m.group(1)}{m.group(2) or ''} × {dec_str(n)}일"
            return v * n, (how if unitless else f"하루 {won(rhu(v))} × {dec_str(n)}일 = {won(rhu(v * n))}"), unitless
    if re.search(r"[×xX*✕]", t):
        parts = [p for p in re.split(r"[×xX*✕]", t) if p]
        if len(parts) < 2:
            return None
        total, shown, unit_seen, weekly = Fraction(1), [], False, False
        for part in parts:
            part = re.sub("|".join(PRICE_WORDS), "", part)
            m = re.search(rf"({KNUM})(만원|원)?", re.sub(r"^[^0-9일이삼사오육륙칠팔구십백천만억.]+", "", part.replace("|", "")))
            if not m:
                return None
            v = korean_number(m.group(1))
            if v is None:
                return None
            if m.group(2) == "만원":
                v *= 10_000
            if re.search(r"[만억원천백]", part):
                unit_seen = True
            if re.match(r"주", part) and re.search(r"(시간|일|회)", part):
                weekly = True
            total *= v
            shown.append(re.sub(r"^[^0-9일이삼사오육륙칠팔구십백천만억.]+", "", part))
        how = " × ".join(shown)
        if weekly:
            total *= WEEKS_PER_MONTH
            how += " × 4.345주"
        return total, how, not unit_seen
    m = re.search(rf"({KNUM})(만원|원|만)?씩({NUM})(건|개|회|번|명|일|시간)", t)
    if m and not any(w in t for w in PRICE_WORDS):
        v = korean_number(m.group(1))
        if v is None:
            return None
        if m.group(2) in ("만", "만원"):
            v *= 10_000
        unitless = m.group(2) is None and not re.search(r"[만억천백]", m.group(1))
        n = Fraction(m.group(3))
        how = f"{m.group(1)}{m.group(2) or ''}씩 × {dec_str(n)}{m.group(4)}"
        return v * n, (how if unitless else f"{won(rhu(v))}씩 × {dec_str(n)}{m.group(4)} = {won(rhu(v * n))}"), unitless
    price_w = next((w for w in PRICE_WORDS if w in t), None)
    if price_w is None:
        return None
    per_person = price_w in PER_PERSON
    m = re.search(rf"{price_w}({KNUM})(만원|원)?", t)
    if not m:
        return None
    price = _price_value(m.group(1) + (m.group(2) or ""), per_person)
    if price is None or price <= 0:
        return None
    rest = t[:m.start()] + " " + t[m.end():]
    head = f"{price_w} {won(rhu(price))}"
    amount, parts = price, [head]
    day_n = re.search(rf"하루({NUM}){COUNT_UNIT}", rest)
    week_n = re.search(rf"(?:주|일주일에?|한주에?)({NUM})(시간|회|번|건|타임|수업|레슨)", rest)
    week_days = re.search(rf"(?:주|일주일에?)({NUM})일", rest)
    everyday = re.search(r"(매일|주7일|쉬는날없이|무휴)", rest)
    month_days = re.search(rf"(?<![주0-9.에])({NUM})일(?!주)", rest)
    plain_n = None
    for mm in re.finditer(rf"(?<![하루주0-9.])(?:월|한달|한달에)?({NUM}){COUNT_UNIT}", rest):
        if day_n and mm.start() <= day_n.end() and mm.end() >= day_n.start():
            continue
        if week_n and mm.start() <= week_n.end() and mm.end() >= week_n.start():
            continue
        plain_n = mm
        break
    heads = re.search(rf"({NUM})명", rest)

    def days_factor():
        if week_days:
            d = Fraction(week_days.group(1))
            return d * WEEKS_PER_MONTH, f"주 {dec_str(d)}일 × 4.345주"
        if everyday:
            return EVERYDAY_DAYS, "한 달 30.4일(매일)"
        if month_days:
            d = Fraction(month_days.group(1))
            return d, f"{dec_str(d)}일"
        return DEFAULT_WEEK_DAYS * WEEKS_PER_MONTH, "한 달 26.07일(주 6일로 봄)"

    if price_w == "일당":
        f, txt = days_factor()
        amount *= f
        parts.append(txt)
    elif day_n:
        n = Fraction(day_n.group(1))
        amount *= n
        parts.append(f"하루 {dec_str(n)}{day_n.group(2)}")
        f, txt = days_factor()
        amount *= f
        parts.append(txt)
    elif week_n:
        n = Fraction(week_n.group(1))
        amount *= n * WEEKS_PER_MONTH
        parts.append(f"주 {dec_str(n)}{week_n.group(2)} × 4.345주")
    elif plain_n:
        n = Fraction(plain_n.group(1))
        amount *= n
        parts.append(f"{dec_str(n)}{plain_n.group(2)}")
    elif not (per_person and heads):
        return None
    if heads and (per_person or price_w not in ("일당",) or True):
        n = Fraction(heads.group(1))
        if n > 0:
            amount *= n
            parts.append(f"{dec_str(n)}명")
    return amount, " × ".join(parts) + f" = {won(rhu(amount))}", False


def _read_part_ratio(t: str, pick: str):
    """일부 매출에 붙는 비율(배달 매출 300의 15%, 240의 10%, 카드 매출 920의 1.5%). 돌려주는 값: (금액, 설명) 또는 None."""
    m = re.search(rf"({KNUM})(만원|만|원)?(?:의|중|중에|에서)({NUM})(?:(?:~|∼|〜|-)({NUM}))?(?:%|퍼센트|프로|퍼)", t)
    if not m:
        return None
    base = korean_number(m.group(1))
    if base is None or base <= 0:
        return None
    if m.group(2) in ("만", "만원"):
        base *= 10_000
    elif m.group(2) != "원" and not re.search(r"[만억]", m.group(1)) and base < 100_000:
        base *= 10_000
    lo, hi = Fraction(m.group(3)), Fraction(m.group(4)) if m.group(4) else Fraction(m.group(3))
    p_ = hi if pick == "high" else lo
    amt = base * p_ / 100
    label = re.sub(r"(의|은|는|중)$", "", t[:m.start()])
    return amt, f"{label + ' ' if label else ''}{won(rhu(base))}의 {dec_str(p_)}% = {won(rhu(amt))}"


def _is_zero_text(compact: str) -> bool:
    """값이 0원이라는 말인지. 「없어」가 들어 있어도 숫자나 다른 뜻이 붙으면 0원으로 보지 않는다."""
    if ZERO_FULL.fullmatch(compact) or re.fullmatch(r"0+원?", compact):
        return True
    m = re.match(r"(?:없음|없어|없습니다|안씀|안써|무료|공짜|해당없음|0원|0만원)", compact)
    if m and not re.search(r"[0-9]", compact[m.end():]):
        return True
    return bool(re.search(r"(없음|없어|없어요|없었어요|없습니다|없다|안씀|안써요?|안나가요?|무료|공짜|안내요|안내|안냄|들지않아요|안들어요|"
                          r"안해요|안합니다|안함|제로)[.!~]*$", compact)) and not re.search(r"[0-9]", compact)


def read_amount(value, pick: str = "low") -> dict:
    """금액 하나를 읽는다.

    state: ok / zero / unknown / invalid / pct / split
    amount: 원 단위 Fraction(만 규칙·기간 환산 전). pct면 percent에 퍼센트(Fraction).
    unitless: 「만」·「억」·「원」 없이 적은 숫자인지(800, 천오백, 3천).
    period: month / day / week / quarter / year / months(몇 달 치, months에 달 수) / biweek(격주).
    split이면 weekday·weekend(하루 금액). everyday: 「매일 40만」처럼 쉬는 날 없는 하루 금액인지.
    how: 단가 × 수량, 일부 매출의 비율처럼 도구가 곱해 만든 금액의 설명.
    deducted: 「이미 빠짐」처럼 매출로 말한 금액에서 이미 빠진 비용인지(state는 zero).
    pick: 범위일 때 고를 쪽. 매출·남는 돈은 low, 비용은 high(남는 돈을 부풀리지 않으려고).
    """
    r = {"state": "invalid", "amount": None, "approx": False, "unitless": False, "period": "month",
         "ranged": False, "low": None, "high": None, "percent": None, "raw": "", "picked": "",
         "weekday": None, "weekend": None, "parts": None, "deducted": False, "months": None, "everyday": False, "how": None}
    if value is None:
        r["state"] = "unknown"
        return r
    if isinstance(value, bool):
        return r
    if isinstance(value, (int, float)):
        v = Fraction(str(value))
        r.update(state="zero" if v == 0 else "ok", amount=v, raw=str(value), picked=str(value))
        return r
    s = str(value).strip()
    r["raw"] = s
    if s == "":
        r["state"] = "unknown"
        return r
    r["approx"] = any(w in s for w in APPROX_WORDS)
    compact = re.sub(r"\s+", "", s)
    if any(w in s for w in UNKNOWN_WORDS) or any(w in compact for w in UNKNOWN_PHRASES):
        r["state"] = "unknown"
        return r
    if any(w in compact for w in DEDUCTED_WORDS):
        r.update(state="zero", amount=Fraction(0), deducted=True)
        return r
    if _is_zero_text(compact):
        r.update(state="zero", amount=Fraction(0))
        return r
    # 「2,3백」처럼 쉼표로 이은 한 자리 두 수는 범위(200~300)로 읽는다(쉼표를 그냥 지우면 23백이 된다)
    s = re.sub(r"(?<![0-9])([1-9])\s*,\s*([1-9])(?=\s*[백천만억])", r"\1~\2", s)
    explicit_won = bool(re.search(r"(₩|KRW|krw)", s) or re.search(r"[0-9일이삼사오육륙칠팔구십백천만억]\s*원(?!가|두|재료)", s))
    t = s.replace(",", "").replace(" ", "")
    t_sep = re.sub(r"(?<=[0-9만원천백])\s+(?=[0-9.]+\s*(?:건|개|회|번|명|일|시간|타임|장|박스|판|그릇|잔|콜|주문|수업|레슨))", "|", s)
    t_sep = t_sep.replace(",", "").replace(" ", "")
    t = re.sub(r"(대략|대충|거의)", "", t)
    # 「주말에만 하루 50만」, 「평일만 하루 30만」은 그 날만의 하루 금액(다른 날은 0원)
    m_only = re.fullmatch(r"(?:매출)?(주말|평일)(?:에만|만|에)(?:하루)?(?:매출)?(.+)", t)
    if m_only and not ("평일" in t and "주말" in t):
        got = _read_number_or_range(_clean(m_only.group(2)), pick)
        if got is None:
            return r
        zero = Fraction(0)
        wd_, we_ = (zero, got[0]) if m_only.group(1) == "주말" else (got[0], zero)
        r.update(state="split", weekday=wd_, weekend=we_, ranged=got[2], period="day",
                 unitless=not explicit_won and not re.search("[만억]", got[1]),
                 picked=f"{m_only.group(1)}만 {got[1]}")
        return r
    # 평일·주말을 나눠 말한 하루 금액
    m = re.search(r"평일(.+?)주말(.+)", t)
    if m:
        wd = _read_number_or_range(_clean(re.sub(r"(하루|일매출|매출)", "", m.group(1))), pick)
        we = _read_number_or_range(_clean(re.sub(r"(하루|일매출|매출)", "", m.group(2))), pick)
        if wd is None or we is None:
            return r
        r.update(state="split", weekday=wd[0], weekend=we[0], ranged=wd[2] or we[2], period="day",
                 unitless=not explicit_won and not re.search("[만억]", wd[1] + we[1]),
                 picked=f"평일 {wd[1]} 주말 {we[1]}")
        return r
    # 단가 × 수량(건당 3300원 880건, 시급 11000 하루 9시간 주7일, 1인당 250 3명, 40만×25). 곱은 도구가 한다
    prod = _read_product(t_sep)
    if prod is not None:
        amt, how, unitless_p = prod
        r.update(state="zero" if amt == 0 else "ok", amount=amt, low=amt, high=amt, picked=how,
                 unitless=unitless_p and not explicit_won, how=how)
        return r
    # 일부 매출에 붙는 비율(배달 매출 300의 15%)
    part = _read_part_ratio(t, pick)
    if part is not None:
        amt, how = part
        r.update(state="zero" if amt == 0 else "ok", amount=amt, low=amt, high=amt, picked=how, how=how)
        return r
    # 기간. 「평일」만 있고 「주말」이 없으면 평일 하루 금액으로 본다
    period = "month"
    if "평일" in t:
        t = t.replace("평일", "")
        period = "day"
    m_half = re.search(r"(상반기|하반기|반기|반년)(?:에|치|동안|마다|간)?", t)
    m_months = re.search(r"([0-9]+|석|두|세|네|넉|다섯|여섯)(?:개월|달)(?:에|치|동안|마다|간)", t)
    if period == "day":
        pass
    elif m_half or m_months:
        period = "months"
        if m_half:
            r["months"] = 6
            t = t[:m_half.start()] + t[m_half.end():]
        else:
            g = m_months.group(1)
            r["months"] = int(g) if g.isdigit() else NATIVE_COUNT.get(g)
            t = t[:m_months.start()] + t[m_months.end():]
        if not r["months"] or r["months"] <= 0:
            return r
        if r["months"] == 1:
            period = "month"
    elif re.search(r"보름(?:에|마다|동안)?", t):
        period = "months"  # 보름은 반 달이라 한 달이면 두 배
        r["months"] = Fraction(1, 2)
        t = re.sub(r"보름(?:에|마다|동안)?", "", t)
    elif re.search(r"(격주|2주|이주)(?:에|마다|동안)?", t):
        period = "biweek"
        t = re.sub(r"(격주|2주|이주)(?:에|마다|동안)?", "", t)
    elif "분기" in t:
        period = "quarter"
        t = re.sub(r"^(?:[1-4]|이번|지난|저번|한|매|올해|작년)?분기", "", t)  # 「1분기 1200」, 「이번 분기에 1200」
        t = re.sub(r"분기(?:당|별|에|마다|동안|치|매출)?", "", t)  # 「1200 분기에」
        t = re.sub(r"^(?:당|별|에|마다|동안|치|매출)", "", t)
    elif re.search(r"(연간|1년|일년|한해|연매출|년매출|연소득|/년)", t) or re.match(r"^(연|년)(?=[0-9일이삼사오육륙칠팔구십백천])", t) \
            or re.match(r"^연(?=[가-힣]{1,5}[0-9])", t):
        period = "year"
    elif re.search(r"(주당|주매출|일주일|한주|매주|/주)", t) or re.match(r"^주(?:에)?(?=[0-9일이삼사오육륙칠팔구십백천])", t):
        period = "week"
    elif re.search(r"(하루|일매출|일평균|매일|/일|일당)", t) or re.match(r"^일(?=[0-9])", t):
        period = "day"
        r["everyday"] = "매일" in t
    t = re.sub(r"(연간|1년|일년|한해|연매출|년매출|연소득|/년|주당|주매출|일주일|한주|매주|/주|하루|일매출|일평균|매일|/일|일당|월매출|월평균|"
               r"한달|매달|/월|이번달|지난달|저번달|이번주|지난주)(?:에|치|동안|간|마다|기준)?", "", t)
    t = re.sub(r"^(연|년|주|월)(?:에)?(?=[0-9일이삼사오육륙칠팔구십백천])", "", t)
    t = re.sub(r"^연(?=[가-힣]{1,5}[0-9])", "", t)
    t = re.sub(r"(한번|한차례|1번|1회)(?:씩|에)?", "", t)
    t = re.sub(r"^일(?=[0-9])", "", t)
    r["period"] = period
    t = _clean(t)
    # 「480만-80만」처럼 뒤가 앞보다 작은 빼기 표기는 범위가 아니라 빼기로 읽는다(범위는 낮은 쪽이 먼저 온다)
    m = re.fullmatch(rf"({KNUM})(?:-|−)({KNUM})", t)
    if m:
        a_s, b_s = m.group(1), m.group(2)
        a, b = korean_number(a_s), korean_number(b_s)
        if a is not None and b is not None:
            if re.search("[만억]", b_s) and not re.search("[만억]", a_s) and a < 10_000:
                a *= 10_000
            if a > b:
                t = f"{a_s}빼기{b_s}"
    t = re.sub(r"에서(.+?)(?:을|를)?(?:빼면|빼고|뺀거|뺀것|뺀|빼서|제외)(?:하면)?$", r"빼기\1", t)
    # 「카드 900 + 현금 300」, 「본점 1200 + 2호점 600」, 「130 빼기 40」처럼 + 나 빼기로 이은 숫자는 도구가 더하고 뺀다
    if re.search(r"[+−]|빼기", t) and not re.search(r"(%|퍼센트|프로|퍼)", t):
        got_parts, signs = [], []
        sign = 1
        for tok in [x for x in re.split(r"(\+|−|빼기)", t) if x]:
            if tok in ("+", "−", "빼기"):
                sign = 1 if tok == "+" else -1
                continue
            p_ = re.sub(r"^[0-9]+(?:호점|호|층|번|점)", "", tok)
            p_ = re.sub(r"^[^0-9일이삼사오육륙칠팔구십백천만억.]+", "", p_)
            g = _read_number_or_range(p_, pick)
            if g is None:
                return r
            got_parts.append(g)
            signs.append(sign)
            sign = 1
        with_unit = [bool(re.search("[만억]", g[1])) for g in got_parts]
        vals = [g[0] * 10_000 if (any(with_unit) and not u and g[0] < 10_000) else g[0] for g, u in zip(got_parts, with_unit)]
        vals = [v * sg for v, sg in zip(vals, signs)]
        total = sum(vals, Fraction(0))
        if total < 0:
            return r
        picked = got_parts[0][1] + "".join((" + " if sg > 0 else " - ") + g[1] for g, sg in zip(got_parts[1:], signs[1:]))
        r.update(state="zero" if total == 0 else "ok", amount=total, low=total, high=total, parts=vals,
                 picked=picked, unitless=not explicit_won and not any(with_unit))
        return r
    # 퍼센트(매출의 40%, 40프로, 25-28프로), 매출의 절반, 1/3, 4할
    if re.search(r"매출의?(절반|반)(?:정도|쯤)?$", compact):
        r.update(state="pct", percent=Fraction(50), low=Fraction(50), high=Fraction(50), picked="절반")
        return r
    m = re.search(r"([0-9]+)/([0-9]+)", t)
    if m and int(m.group(2)) > 0 and "매출" in s:
        pc = Fraction(int(m.group(1)), int(m.group(2))) * 100
        r.update(state="pct", percent=pc, low=pc, high=pc, picked=f"{m.group(1)}/{m.group(2)}")
        return r
    m = re.fullmatch(r"(?:매출의?)?([0-9])할", t)
    if m:
        pc = Fraction(int(m.group(1)) * 10)
        r.update(state="pct", percent=pc, low=pc, high=pc, picked=f"{m.group(1)}할")
        return r
    m = re.search(r"([0-9.]+(?:(?:~|∼|〜|-)[0-9.]+)?)(?:%|퍼센트|프로|퍼)", t)
    if m:
        got = _read_number_or_range(m.group(1), pick)
        if got is None:
            return r
        r.update(state="pct", percent=got[0], ranged=got[2], low=got[3], high=got[4], picked=got[1])
        return r
    got = _read_number_or_range(t, pick)
    if got is None:
        return r
    v, picked, ranged, lo, hi = got
    r.update(state="zero" if v == 0 else "ok", amount=v, ranged=ranged, low=lo, high=hi, picked=picked,
             unitless=not explicit_won and not re.search("[만억]", picked))
    return r


def parse_amount(value) -> tuple:
    """간단히 쓰는 금액 읽기(만 규칙·기간 환산 없음). 돌려주는 값: (상태, 원 단위 정수, 「약」이 있었는지)."""
    r = read_amount(value)
    if r["state"] in ("ok", "zero"):
        return (r["state"], rhu(r["amount"]), r["approx"])
    return (r["state"] if r["state"] in ("unknown", "invalid") else "invalid", None, r["approx"])


TIME_TOKEN = r"(오전|아침|오후|저녁|밤|새벽)?([0-9]{1,2})(?::([0-9]{2})|시(반)?)"
CLOCK = re.compile(TIME_TOKEN + r"(?:부터|~|∼|〜|-|에서)" + TIME_TOKEN)


def _clock_fmt(x: Fraction) -> str:
    x = x % 24
    hh = floor_f(x)
    mm = rhu((x - hh) * 60)
    return f"{hh}시" if mm == 0 else f"{hh}시 {mm}분"


def _clock(prefix, hh, mm, half) -> Fraction:
    h = Fraction(int(hh))
    if mm:
        h += Fraction(int(mm), 60)
    if half:
        h += Fraction(1, 2)
    if prefix in ("오후", "저녁", "밤") and h < 12:
        h += 12
    return h


NATIVE_HOURS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10,
                "열한": 11, "열두": 12, "열세": 13, "열네": 14, "열다섯": 15, "열여섯": 16, "열일곱": 17, "열여덟": 18, "스무": 20}
WEEK = "월화수목금토일"
DAY_SPEC = (r"(평일|주중|주말|[월화수목금토일](?:요일)?(?:~|∼|〜|-|부터)[월화수목금토일](?:요일)?(?:까지)?"
            r"|[월화수목금토일]요일(?:(?:[,·/와과랑및]|이랑|하고|그리고)?[월화수목금토일]요일)*"
            r"|[월화수목금토일](?:[,·/]?[월화수목금토일])+)")
OFF_WORDS = r"(?:은|는|엔|에는|에|도|만)?(?:정기)?(?:휴무|쉬|쉼|휴일|노는|놀|안나가|안열|휴점|빼고)"
BREAK_RE = rf"(?:점심|쉬는시간|휴게시간|휴게|브레이크타임|브레이크|밥먹는시간|식사시간|식사)(?:시간)?(?:은|을|도)?({NUM})시간(?:은|을)?(?:빼고|빼면|제외|뺀|빼서|빼야|쉬|쉼)?"


def _day_set(spec: str):
    spec = spec.replace("요일", "").replace("까지", "")
    if spec in ("평일", "주중"):
        return {0, 1, 2, 3, 4}
    if spec == "주말":
        return {5, 6}
    m = re.fullmatch(r"([월화수목금토일])(?:~|∼|〜|-|부터)([월화수목금토일])", spec)
    if m:
        a, b = WEEK.index(m.group(1)), WEEK.index(m.group(2))
        return set(range(a, b + 1)) if a <= b else set(range(a, 7)) | set(range(0, b + 1))
    chars = re.sub(r"[,·/와과랑및]", "", spec)
    if re.fullmatch(r"[월화수목금토일]{1,7}", chars):
        return {WEEK.index(c) for c in chars}
    return None


def _days_label(days: list[int]) -> str:
    days = sorted(days)
    if days == [0, 1, 2, 3, 4]:
        return "평일"
    if days == [5, 6]:
        return "주말"
    if len(days) >= 3 and days == list(range(days[0], days[-1] + 1)):
        return f"{WEEK[days[0]]}~{WEEK[days[-1]]}"
    if len(days) == 1:
        return f"{WEEK[days[0]]}요일"
    return "·".join(WEEK[d] for d in days)


def _clock_span(m) -> Fraction:
    """시계 시간 구간 하나의 길이. 끝이 시작보다 이르면 12시간씩 넘기고, 「새벽」이면 다음 날로 본다(12시~새벽 2시는 14시간)."""
    start = _clock(*m.group(1, 2, 3, 4))
    end = _clock(*m.group(5, 6, 7, 8))
    if m.group(5) == "새벽" and end <= start:
        end += 24
    for _ in range(2):
        if end <= start:
            end += 12
    return end - start


def _hours_normalize(t: str) -> str:
    """일한 시간 글자를 계산하기 쉬운 모양으로 바꾼다: 고유어·한자어 수, 「7시간 반」, 「1시간 20분」, 「30분」, 「일일」."""
    t = t.replace("일일", "하루")
    t = re.sub(r"(수업|수강)", "강습", t)
    t = re.sub(r"(휴무없이|쉬는날없이|휴일없이|쉬지않고|하루도안쉬고|연중무휴|무휴)", "매일", t)
    t = re.sub(r"(공휴일|명절|빨간날)(?:은|엔|에는)?(?:휴무|쉬어요|쉬고|쉼|쉬)", "", t)
    for w, n in sorted(NATIVE_HOURS.items(), key=lambda x: -len(x[0])):
        t = re.sub(w + r"(?=시간|번|회|타임)", str(n), t)

    def sino(m):
        v = korean_number(m.group(1))
        return dec_str(v) if v else m.group(1)
    t = re.sub(r"(?<![가-힣])([일이삼사오육륙칠팔구십백]+)(?=시간|일(?!주|요|했|해|하|당|매|평|간))", sino, t)
    t = re.sub(r"(?<=[가-힣])([이삼사오육륙칠팔구십][일이삼사오육륙칠팔구십]*)(?=시간)", sino, t)
    t = re.sub(r"(?<=시간)([일이삼사오육륙칠팔구십]+)(?=일)", sino, t)
    t = re.sub(rf"({NUM})시간({NUM})분", lambda m: f"{dec_str(round(Fraction(m.group(1)) + Fraction(m.group(2)) / 60, 2))}시간", t)
    t = re.sub(rf"({NUM})시간반", lambda m: f"{dec_str(Fraction(m.group(1)) + Fraction(1, 2))}시간", t)
    t = re.sub(rf"(?<![0-9.시])({NUM})분", lambda m: f"{dec_str(round(Fraction(m.group(1)) / 60, 2))}시간", t)
    return t


def _read_total_hours(t: str):
    """한 달·분기·1년 총시간과 가게 여러 곳 시간의 합. 돌려주는 값: (한 달 시간, 설명) 또는 None."""
    m = re.fullmatch(rf"(?:한달|월|지난달|이번달|저번달|매달|한달에|월에|한달동안|지난달에)?(?:총)?({NUM})시간", t)
    if m:
        return Fraction(m.group(1)), None
    m = re.fullmatch(rf"(?:[1-4]|이번|지난|저번|한|매)?분기(?:에|동안|당)?(?:총)?({NUM})시간", t)
    if m:
        v = Fraction(m.group(1))
        return round1(v / 3), f"한 분기 {dec_str(v)}시간 ÷ 3달"
    m = re.fullmatch(rf"(?:1년|일년|연간|연|한해|작년|올해)(?:에|동안|간)?(?:총)?({NUM})시간", t)
    if m:
        v = Fraction(m.group(1))
        return round1(v / 12), f"1년 {dec_str(v)}시간 ÷ 12달"
    t2 = re.sub(r"(?:(?<=\+)|^)(?!하루|주|매일|평일|주말|주중|월|한달|분기|연|1년|일주일)[가-힣]+?(?:은|는|에서|엔)?(?=[0-9])", "", t)
    m = re.fullmatch(rf"({NUM})(?:시간)?(?:\+{NUM}(?:시간)?)+", t2)
    if m:
        t = t2
        vals = [Fraction(x) for x in re.findall(NUM, t)]
        return sum(vals, Fraction(0)), " + ".join(f"{dec_str(v)}시간" for v in vals)
    return None


def _read_schedule(t: str):
    """요일·쉬는 날·쉬는 시간·두 구간처럼 한 주 일정으로 말한 일한 시간. 읽을 일정 말이 없으면 None.
    돌려주는 값: read_hours와 같은 모양의 dict. 읽지 못한 요일·휴무 말이 남으면 h는 None이고 unclear가 True."""
    clocks = list(CLOCK.finditer(t))
    signal = (re.search(DAY_SPEC, t) or re.search(r"(휴무|쉬|쉼|휴일|일주일에|한주에|주[0-9.]+(?:회|번)|주(?:하루|이틀|사흘)|[0-9]일제|한번에|회당|실제로|새벽|점심|휴게|브레이크|식사|나머지|한달에[0-9.]+(?:번|회))", t)
              or re.search(BREAK_RE, t) or len(clocks) >= 2)
    if not signal:
        return None
    r = {"h": None, "days": None, "how": None, "default_days": False, "zero": False, "unclear": False}
    used = []  # 읽은 글자 범위

    def mark(m):
        used.append(m.span())

    offs: set[int] = set()
    half_off = Fraction(0)  # 「격주 일요일 휴무」처럼 두 주에 한 번 쉬는 날
    for m in re.finditer(DAY_SPEC + OFF_WORDS, t):
        ds = _day_set(m.group(1))
        if ds is None:
            continue
        if t[max(0, m.start() - 2):m.start()] == "격주":
            half_off += Fraction(len(ds), 2)
            used.append((m.start() - 2, m.end()))
            continue
        offs |= ds
        mark(m)
    week_n = re.search(rf"(?:주|일주일에?|한주에?)({NUM})일(?!휴무|쉬|쉼)", t) or re.search(rf"({NUM})일제", t)
    if week_n:
        mark(week_n)
    assign: dict[int, Fraction] = {}
    groups: list[tuple[set, Fraction, str]] = []
    bare: set[int] = set()  # 시간 없이 말한 요일(「10:00~22:00 월~토」)
    for m in re.finditer(DAY_SPEC, t):
        if any(a <= m.start() < b for a, b in used):
            continue
        ds = _day_set(m.group(1))
        if ds is None:
            continue
        after = t[m.end():]
        mh = re.match(rf"(?:은|는|엔|에는|에|도|만|요|씩)?(?:하루)?({NUM})시간(?:씩)?", after) or \
            re.match(rf"(?:은|는|엔|에는|에|도|만|요)?(?![월화수목금토일])([가-힣]{{1,6}}?)({NUM})시간(?:씩|더|추가)?", after)
        if mh and mh.lastindex == 2:
            if re.search(r"(쉬|휴무|휴일|하루|매일)", mh.group(1)):
                mh = None
        if mh:
            hrs = Fraction(mh.group(mh.lastindex))
            used.append((m.start(), m.end() + mh.end()))
        else:
            mc = CLOCK.match(re.sub(r"^(?:은|는|엔|에는|에|도|만|요)", "", after))
            if not mc:
                bare |= ds
                used.append(m.span())
                continue
            hrs = _clock_span(mc)
            skip = len(after) - len(re.sub(r"^(?:은|는|엔|에는|에|도|만|요)", "", after))
            used.append((m.start(), m.end() + skip + mc.end()))
        for d in ds:
            assign[d] = hrs
        groups.append((ds, hrs, m.group(1)))
    rest_m = re.search(rf"나머지(?:는|날은?|요일은?|날)?({NUM})시간", t)
    if rest_m and assign:
        for d in range(7):
            if d not in assign and d not in offs:
                assign[d] = Fraction(rest_m.group(1))
        mark(rest_m)
    brk = Fraction(0)
    for m in re.finditer(BREAK_RE, t):
        brk += Fraction(m.group(1))
        mark(m)
    lunch = re.search(r"(?:점심|식사)(?:시간)?(?:은|을)?(?:빼고|빼면|제외)", t)
    if lunch and not brk:
        brk = Fraction(1)
        mark(lunch)
    real = re.search(rf"실제로?(?:일하는|일한)(?:건|거|시간은?|시간)?({NUM})시간", t)
    if real:
        mark(real)

    week_off = re.search(rf"주({NUM}|하루|이틀|사흘)(?:일|회|번)?(?:휴무|쉬|쉼)", t)
    month_off = re.search(rf"(?:한달|월|매달|한달에)에?({NUM}|하루|이틀|사흘)(?:번|회|일)?(?:휴무|쉬|쉼|노는)", t)
    sessions = re.search(rf"(?:주|일주일에?|한주에?)(?:({NUM})(?:회|번|일)|(하루|이틀|사흘))(?!휴무|쉬|쉼)", t)
    month_sessions = re.search(rf"(?:한달에?|월)({NUM})(?:번|회)(?!휴무|쉬|쉼)", t)
    per_session = re.search(rf"(?:한번에|회당|번에|1회|한번)({NUM})시간", t)
    week_off = re.search(rf"(?:주|일주일에?|한주에?)({NUM}|하루|이틀|사흘)(?:일|회|번)?(?:휴무|쉬|쉼)", t)
    for m in (week_n, week_off, month_off, sessions, month_sessions, per_session):
        if m:
            mark(m)
    word_n = {"하루": 1, "이틀": 2, "사흘": 3}

    def as_num(x):
        return Fraction(word_n[x]) if x in word_n else Fraction(x)

    def done(h, days, how):
        r.update(h=round1(h) if h is not None else None, days=days, how=how)
        rest = t
        for a, b in sorted(used, reverse=True):
            rest = rest[:a] + " " + rest[b:]
        if re.search(r"(요일|휴무|쉬|쉼|평일|주말|주중)", rest) or re.search(DAY_SPEC, rest):
            r.update(h=None, how=None, unclear=True)
        return r

    base_daily = None
    if assign:
        tmp = t
        for a, b in sorted(used, reverse=True):
            tmp = tmp[:a] + " " * (b - a) + tmp[b:]
        bm = re.search(rf"하루({NUM})시간", tmp) or (re.search(rf"(?<![0-9.])({NUM})시간", tmp) if week_n else None)
        if bm:
            base_daily = Fraction(bm.group(1))
            mark(bm)
    if assign and base_daily is not None:
        if week_n:
            bd = Fraction(week_n.group(1)) - half_off
        elif offs or half_off:
            bd = Fraction(7 - len(offs)) - half_off
        else:
            bd = DEFAULT_WEEK_DAYS
            r["default_days"] = True
        extra = sum(assign.values(), Fraction(0))
        parts = [f"주 {dec_str(bd)}일 × 하루 {dec_str(base_daily)}시간"] + [
            f"{_days_label([d])} {dec_str(assign[d])}시간" for d in sorted(assign)]
        return done((bd * base_daily + extra) * WEEKS_PER_MONTH, bd * WEEKS_PER_MONTH, "(" + " + ".join(parts) + ") × 4.345주")
    if assign and (bare - set(assign) - offs):
        r["unclear"] = True  # 「토요일은 반만」처럼 시간 없이 말한 요일이 남았다
        return r
    if assign and 6 in assign and 5 not in assign and 5 not in offs and any(d in assign for d in range(5)):
        r["unclear"] = True  # 「평일 10시간 일요일 6시간」처럼 일요일은 말했는데 토요일이 빠지면 토요일을 쉬는지 몰라 다시 묻는다
        return r
    if assign:
        for d in offs:
            assign.pop(d, None)
        if not assign:
            return done(None, None, None)
        weekly = Fraction(0)
        parts = []
        by_hours: dict[Fraction, list[int]] = {}
        for d in sorted(assign):
            by_hours.setdefault(assign[d], []).append(d)
        for hrs, days in sorted(by_hours.items(), key=lambda kv: min(kv[1])):
            eff = hrs - brk if brk and hrs > brk else hrs
            weekly += eff * len(days)
            label = _days_label(days)
            hh = dec_str(eff)
            parts.append(f"{label} 하루 {hh}시간 × {len(days)}일" if len(days) > 1 else f"{label} {hh}시간")
        how = "(" + " + ".join(parts) + ") × 4.345주"
        if brk:
            how += f", 쉬는 시간 하루 {dec_str(brk)}시간 뺌"
        return done(weekly * WEEKS_PER_MONTH, len(assign) * WEEKS_PER_MONTH, how)
    weekly_h = re.search(rf"(?:주|일주일에?|한주에?)({NUM})시간", t)
    if weekly_h:
        mark(weekly_h)
        w = Fraction(weekly_h.group(1))
        return done(w * WEEKS_PER_MONTH, None, f"주 {dec_str(w)}시간 × 4.345주")
    def count_of(m):
        return as_num(m.group(2)) if m.group(2) else Fraction(m.group(1))
    if sessions and per_session and not week_n:
        n, hh = count_of(sessions), Fraction(per_session.group(1))
        return done(n * hh * WEEKS_PER_MONTH, n * WEEKS_PER_MONTH, f"주 {dec_str(n)}회 × 한 번에 {dec_str(hh)}시간 × 4.345주")
    if month_sessions and per_session:
        n, hh = Fraction(month_sessions.group(1)), Fraction(per_session.group(1))
        return done(n * hh, n, f"한 달 {dec_str(n)}회 × 한 번에 {dec_str(hh)}시간")
    daily = None
    dtxt = ""
    if real:
        daily = Fraction(real.group(1))
    elif clocks:
        daily = sum((_clock_span(c) for c in clocks), Fraction(0))
        for c in clocks:
            mark(c)
        dtxt = "·".join(c.group(0) for c in clocks)
    else:
        m = re.search(rf"하루({NUM})시간", t) or re.search(rf"({NUM})시간", t)
        if m:
            daily = Fraction(m.group(1))
            mark(m)
    if daily is None:
        return done(None, None, None)
    if brk and daily > brk:
        daily -= brk
    if bare and not assign and week_n:
        r["unclear"] = True  # 「주 6일」과 따로 말한 요일(일요일 재고정리)을 어떻게 더할지 몰라 다시 묻는다
        return r
    if bare and not assign:
        days_ = sorted(d for d in bare if d not in offs)
        if days_:
            hh = dec_str(daily)
            how = f"({_days_label(days_)} 하루 {hh}시간 × {len(days_)}일) × 4.345주"
            return done(daily * len(days_) * WEEKS_PER_MONTH, len(days_) * WEEKS_PER_MONTH, how)
    dtext = f"하루 {dec_str(daily)}시간" + (f"({dtxt}, 쉬는 시간 {dec_str(brk)}시간 뺌)" if dtxt and brk else
                                           (f"({dtxt})" if dtxt else (f"(쉬는 시간 {dec_str(brk)}시간 뺌)" if brk else "")))
    if week_n:
        wd = Fraction(week_n.group(1)) - half_off
    elif sessions:
        wd = count_of(sessions)
    elif month_sessions:
        n = Fraction(month_sessions.group(1))
        return done(daily * n, n, f"{dtext} × 한 달 {dec_str(n)}번")
    elif offs or half_off:
        wd = Fraction(7 - len(offs)) - half_off
    elif week_off:
        wd = 7 - as_num(week_off.group(1))
    else:
        wd = None
    if month_off and wd is None:
        days = EVERYDAY_DAYS - as_num(month_off.group(1))
        return done(daily * days, days, f"{dtext} × (30.4일 - 쉬는 날 {dec_str(as_num(month_off.group(1)))}일)")
    if wd is not None and wd > 0:
        return done(daily * wd * WEEKS_PER_MONTH, wd * WEEKS_PER_MONTH, f"주 {dec_str(wd)}일 × {dtext} × 4.345주")
    md = re.search(rf"(?<![주0-9.])({NUM})일(?!주)", t)
    if md:
        mark(md)
        d = Fraction(md.group(1))
        return done(daily * d, d, f"{dtext} × {dec_str(d)}일")
    if re.search(r"(매일|쉬는날없이|휴무없이|무휴|주7일)", t):
        return done(daily * EVERYDAY_DAYS, EVERYDAY_DAYS, f"매일 {dtext} × 30.4일")
    r["default_days"] = True
    return done(daily * DEFAULT_WEEK_DAYS * WEEKS_PER_MONTH, DEFAULT_WEEK_DAYS * WEEKS_PER_MONTH, f"주 6일 × {dtext} × 4.345주")


def read_hours(value) -> dict:
    """일한 시간을 한 달 시간으로 읽는다.

    받는 표기: 260, 260시간, 한 달 260시간, 분기 480시간, 1년 2000시간, 250 + 125, 10*26, 하루 10시간 26일, 10시간씩 26일,
    주6일 10시간씩, 일주일에 6일, 5일제, 매일 12시간, 주 60시간, 평일 10시간 주말 13.5시간, 월~토 10시간, 화~토 10시간 일요일 6시간,
    수요일 휴무, 월·화 휴무, 한 달 2번 휴무, 9시부터 6시까지 25일, 10:00~22:00, 12시~새벽 2시, 점심 1시간 빼고,
    11시~2시·5시~10시, 주3회 한 번에 2시간, 7시간 반, 30분, 열 시간.
    주 단위는 4.345주를 곱해 소수 첫째 자리로 반올림한다. 쉬는 날을 모르면 주 6일로 본다.
    돌려주는 값: h(한 달 시간), days(한 달 일한 날), how(환산 설명), default_days(주 6일로 봤는지),
    zero(「0시간」처럼 일한 시간이 0이라고 했는지. 이때 h는 None), unclear(요일·휴무 말을 다 읽지 못해 다시 물어야 하는지).
    """
    r = {"h": None, "days": None, "how": None, "default_days": False, "zero": False, "unclear": False}
    if value is None or isinstance(value, bool):
        return r
    if isinstance(value, (int, float)):
        v = Fraction(str(value))
        if v > 0:
            r["h"] = v
        r["zero"] = v == 0
        return r
    t = str(value).replace(",", "").replace(" ", "")
    t = re.sub(r"(약|정도|쯤|대략|씩|평균|내외|가량|남짓|동안|근무시간|근무|일한시간은?|일했어요|일해요|일했고|일함|일하고|일했습니다|해요|했어요|"
               r"저는|제가|이상|넘게|총)", "", t)
    t = re.sub(r"^(?:한|대충|거의)(?=[0-9일이삼사오육륙칠팔구십백])", "", t)
    if t == "":
        return r
    t = re.sub(r"^(?:와이프|아내|남편|신랑|엄마|어머니|아버지|아빠|부모님|가족|딸|아들|동생|형|누나|언니|오빠|친구)(?:은|는|이|가|도|랑|이랑)?", "", t)
    t = _hours_normalize(t)
    if "+" in t and not re.fullmatch(rf"({NUM})(?:시간)?(?:\+{NUM}(?:시간)?)+", t):
        subs = [read_hours(re.sub(r"^(?!하루|주|매일|평일|주말|주중|월|한달|분기|연|1년|일주일)[가-힣]+?(?:은|는|에서|엔)?"
                                  r"(?=[0-9]|하루|주|매일|평일|주말|주중|월|한달|분기|1년|일주일)", "", x))
                for x in t.split("+") if x]
        if len(subs) > 1 and all(x["h"] for x in subs):
            tot = sum((x["h"] for x in subs), Fraction(0))
            r.update(h=round1(tot), how=" + ".join(x["how"] or f"{dec_str(x['h'])}시간" for x in subs))
            return r
    total = _read_total_hours(t)
    if total is not None:
        v, how = total
        if v > 0:
            r.update(h=v, how=how)
        else:
            r["zero"] = True
        return r
    sched = _read_schedule(t)
    if sched is not None and (sched["h"] is not None or sched["unclear"]):
        return sched
    week_days = None
    everyday = False
    m = re.search(rf"주({NUM})일", t)
    if m:
        week_days = Fraction(m.group(1))
    elif re.search(r"(매일|쉬는날없이|휴무없이|무휴|연중무휴|주7일)", t):
        everyday = True
    elif re.search(r"(주1회휴무|주1일휴무|[월화수목금토일]요일(?:만)?휴무|[월화수목금토일]요일(?:만)?쉬)", t):
        week_days = Fraction(6)
    elif re.search(r"(주2회휴무|주2일휴무|주말휴무)", t):
        week_days = Fraction(5)
    # 평일·주말 나눠 말한 하루 시간
    mw = re.search(rf"평일({NUM})시간", t)
    me = re.search(rf"주말({NUM})시간", t)
    if mw or me:
        weekly = Fraction(0)
        days = 0
        parts = []
        if mw:
            weekly += Fraction(mw.group(1)) * 5
            days += 5
            parts.append(f"평일 하루 {dec_str(Fraction(mw.group(1)))}시간 × 5일")
        if me:
            weekly += Fraction(me.group(1)) * 2
            days += 2
            parts.append(f"주말 하루 {dec_str(Fraction(me.group(1)))}시간 × 2일")
        r.update(h=round1(weekly * WEEKS_PER_MONTH), days=days * WEEKS_PER_MONTH,
                 how="(" + " + ".join(parts) + ") × 4.345주")
        return r
    # 주 W시간
    m = re.search(rf"(?:주|일주일에?|한주에?)({NUM})시간", t)
    if m:
        w = Fraction(m.group(1))
        r.update(h=round1(w * WEEKS_PER_MONTH), how=f"주 {dec_str(w)}시간 × 4.345주")
        return r
    # 하루 시간: 시계 시간, 「하루 H시간」, 날 정보와 같이 쓴 「H시간」
    daily = None
    clock_text = None
    m = CLOCK.search(t)
    if m:
        daily = _clock_span(m)
        start = _clock(*m.group(1, 2, 3, 4))
        clock_text = f"{_clock_fmt(start)}부터 {_clock_fmt(start + daily)}까지"
    else:
        m = re.search(rf"하루({NUM})시간", t)
        if m:
            daily = Fraction(m.group(1))
    days_m = re.search(rf"(?<![주0-9.])({NUM})일(?!주)", t)
    if daily is None and (week_days is not None or everyday or days_m):
        m = re.search(rf"({NUM})시간", t)
        if m:
            daily = Fraction(m.group(1))
    if daily is not None and daily == 0 and not clock_text:
        r["zero"] = True
        return r
    if daily is not None and daily > 0:
        dtxt = f"{clock_text}(하루 {dec_str(daily)}시간)" if clock_text else f"하루 {dec_str(daily)}시간"
        if week_days is not None:
            r.update(h=round1(daily * week_days * WEEKS_PER_MONTH), days=week_days * WEEKS_PER_MONTH,
                     how=f"주 {dec_str(week_days)}일 × {dtxt} × 4.345주")
        elif everyday:
            r.update(h=round1(daily * EVERYDAY_DAYS), days=EVERYDAY_DAYS, how=f"매일 {dtxt} × 30.4일")
        elif days_m:
            d = Fraction(days_m.group(1))
            r.update(h=daily * d, days=d, how=(f"{dtxt} × {dec_str(d)}일" if clock_text else None))
        else:
            r.update(h=round1(daily * DEFAULT_WEEK_DAYS * WEEKS_PER_MONTH), days=DEFAULT_WEEK_DAYS * WEEKS_PER_MONTH,
                     how=f"주 6일 × {dtxt} × 4.345주", default_days=True)
        return r
    s = t.replace("시간", "").replace("일", "")
    m = re.fullmatch(rf"({NUM})[*×xX]({NUM})", s)
    if m:
        r["h"] = Fraction(m.group(1)) * Fraction(m.group(2))
    elif re.fullmatch(NUM, s):
        r["h"] = Fraction(s)
    if r["h"] is not None and r["h"] <= 0:
        r["zero"] = r["h"] == 0
        r["h"] = None
    return r


def parse_hours(value):
    """한 달 일한 시간만 돌려준다."""
    return read_hours(value)["h"]


def match_industry(text: str | None) -> str | None:
    if not text:
        return None
    for name in CHECKLISTS:
        if text.strip() == name:
            return name
    t = text.replace(" ", "")
    for name, words in INDUSTRY_KEYWORDS:
        if any(w in t for w in words):
            return name
    return None


def check_for(name: str) -> str:
    for words, sentence in CHECK_HINTS:
        if any(w in name for w in words):
            return sentence
    return DEFAULT_CHECK


def _is_given(item: str, given: list[str]) -> bool:
    """체크리스트 항목이 사장님이 적은 비용 이름(공백 뺀 것) 중 하나와 같은 비용인지."""
    tokens = [t for t in item.replace(" ", "").split("·") if len(t) >= 2]
    tokens += list(ITEM_ALIASES.get(item, ()))
    skip = ITEM_EXCLUDES.get(item, ())
    return any(any(t in g for t in tokens) for g in given if not any(x in g for x in skip))


def _in_group(group: str, names: list[str]) -> bool:
    return any(any(w in n for w in GROUP_WORDS[group]) for n in names)


def input_template(industry: str | None, sales: str = "", hours: str = "", given: list | None = None) -> str:
    """입력 틀. 사장님이 이미 말한 비용(given: 이름, 금액 원문)은 채워 두고, 체크리스트에서 빠진 항목만 빈칸으로 둔다."""
    given = given or []
    given_names = [n.replace(" ", "") for n, _ in given]
    items = [n for n in (CHECKLISTS.get(industry or "") or DEFAULT_CHECKLIST) if not _is_given(n, given_names)]
    lines = [
        "```",
        "[어디남나 입력 틀]",
        f"업종: {industry or ''}",
        "기간: 지난달",
        f"매출: {sales}",
        "부가세: 포함 / 별도 / 모름",
        f"일한 시간: {hours} (예: 주6일 10시간씩)",
        "비용:",
    ]
    lines += [f"- {n}: {a}" for n, a in given]
    lines += [f"- {n}: " for n in items]
    lines.append("```")
    return "\n".join(lines)


def read_months(value) -> Fraction | None:
    """한 번에 낸 돈을 나눌 기간(5년, 3년 반, 60개월, 오 년, 5)을 달 수로 읽는다. 숫자만 있으면 30 이하는 연, 넘으면 달."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = Fraction(str(value))
        return (v * 12 if v <= 30 else v) if v > 0 else None
    t = str(value).replace(" ", "").replace(",", "")
    t = re.sub(r"(약|정도|쯤|대략|사용|쓸|예정|동안|이상|생각)", "", t)
    m = re.search(r"([0-9.일이삼사오육륙칠팔구십]+)년(반)?([0-9일이삼사오육륙칠팔구십]+)(?:개월|달)", t)
    if m:
        y, mo = korean_number(m.group(1)), korean_number(m.group(3))
        if y and mo is not None:
            v = (y + (Fraction(1, 2) if m.group(2) else 0)) * 12 + mo
            return v if v > 0 else None
    m = re.search(r"([0-9.일이삼사오육륙칠팔구십]+)(개월|달)", t)
    if m:
        v = korean_number(m.group(1))
        return v if v and v > 0 else None
    m = re.search(r"([0-9.일이삼사오육륙칠팔구십]+)년(반)?", t)
    if m:
        v = korean_number(m.group(1))
        return (v + (Fraction(1, 2) if m.group(2) else 0)) * 12 if v and v > 0 else None
    v = korean_number(t)
    return (v * 12 if v <= 30 else v) if v and v > 0 else None


def read_share(value) -> dict:
    """동업일 때 사장님 몫(5:5, 6대4, 50%, 절반, 1/3, 3분의 1). share는 0보다 크고 1보다 작은 Fraction.
    front: 「6:4」처럼 앞뒤가 달라 앞쪽을 사장님 몫으로 봤는지. none: 동업이 아니라고 했는지. bad: 읽지 못했는지."""
    r = {"share": None, "desc": "", "front": False, "none": False, "bad": False, "raw": ""}
    if value is None or isinstance(value, bool):
        return r
    s = str(value).replace(" ", "")
    r["raw"] = str(value).strip()
    if s == "":
        return r
    if s in ("0", "0%", "100%", "1") or any(w in s for w in NONE_WORDS):
        r["none"] = True
        return r
    sh = None
    m = re.search(rf"({NUM})(?::|대|對)({NUM})", s)
    if m and Fraction(m.group(1)) > 0 and Fraction(m.group(2)) > 0:
        a, b = Fraction(m.group(1)), Fraction(m.group(2))
        sh = a / (a + b)
        r["front"] = a != b
        r["desc"] = f"{m.group(1)}:{m.group(2)}, {dec_str(sh * 100)}%"
    else:
        m = re.search(rf"({NUM})(?:%|퍼센트|프로|퍼)", s)
        m2 = re.search(r"([0-9]+)/([0-9]+)", s)
        m3 = re.search(r"([0-9일이삼사오육칠팔구십]+)분의([0-9일이삼사오육칠팔구십]+)", s)
        if m:
            sh = Fraction(m.group(1)) / 100
        elif m2 and int(m2.group(2)) > 0:
            sh = Fraction(int(m2.group(1)), int(m2.group(2)))
        elif m3:
            den, num = korean_number(m3.group(1)), korean_number(m3.group(2))
            sh = num / den if den and num else None
        elif any(w in s for w in ("절반", "반반")) or s in ("반", "반씩", "반이요", "반이에요"):
            sh = Fraction(1, 2)
        if sh is not None:
            r["desc"] = f"{dec_str(sh * 100)}%"
    if sh is None or not (0 < sh < 1):
        r["bad"] = True
        return r
    r["share"] = sh
    return r


def split_negative(value):
    """남는 돈의 적자 표기(-200, 마이너스 200, 200 적자, 적자 200만)를 떼어 낸다. 돌려주는 값: (적자인지, 뗀 값)."""
    if value is None or isinstance(value, bool):
        return False, value
    if isinstance(value, (int, float)):
        return value < 0, (-value if value < 0 else value)
    s = str(value)
    if not (re.search(NEG_SIGN, s) or any(w in s for w in NEG_WORDS)):
        return False, value
    return True, re.sub(NEG_STRIP, "", re.sub(NEG_SIGN, "", s))


def won_signed(n: int) -> str:
    return won(n) if n >= 0 else "-" + won(-n)


def bar_table(sales_won: int, cost_rows: list, extra_rows: list, final_label: str, final_amount: int) -> list[str]:
    """꼼꼼 막대: 매출이 어디로 가는지. 큰 비용 4개와 그 밖 비용, 시간 값 같은 몫, 마지막에 남는 돈. 합계는 매출과 같다."""
    rows = sorted([row for row in cost_rows if row[1] > 0], key=lambda row: (-row[1], row[2]))
    data = [(n, a) for n, a, _ in rows[:4]]
    if rows[4:]:
        data.append((f"그 밖 비용 {len(rows[4:])}개", sum(a for _, a, _ in rows[4:])))
    data += [(n, a) for n, a in extra_rows if a > 0]
    data.append((final_label, final_amount))
    out = [f"**매출 {won(sales_won)}이 어디로 가나** (막대 한 칸 = 매출의 {BAR_PCT}%)", "",
           "| 항목 | 매출 대비 | 금액 | 막대 |", "|---|---:|---:|---|"]
    for label, amount in data:
        cells = max(1, rhu(Fraction(amount * 100, sales_won * BAR_PCT))) if amount > 0 else 0
        bar = ("█" * min(cells, 20) + ("…" if cells > 20 else "")) if amount > 0 else ("모자라요" if amount < 0 else "")
        out.append(f"| {label} | {pct(amount, sales_won)}% | {won_signed(amount)} | {bar} |")
    return out


def thorough_checklist(industry, delivery, staff, vat, sales_won, net_won, monthly_rows, h, fam, share_rd,
                       one_time_rows, one_time_none, principal_rows, principal_none, confirmed,
                       franchise: bool = False, delivery_fee_names=frozenset()) -> tuple[list[str], int, int]:
    """꼼꼼 점검표. monthly_rows: [(이름, 금액 또는 None)]. 돌려주는 값: (줄, 빈칸 수, 모름 수).
    「다 말했어요」(confirmed)면 빈칸은 없는 것으로 본다."""
    items = list(CHECKLISTS.get(industry or "") or DEFAULT_CHECKLIST)
    if industry == "동네 가게·카페·음식점" and delivery:
        items += [DELIVERY_ITEM, DELIVERY_COST_ITEM]
    if staff:
        items.append(STAFF_ITEM)
    if franchise:
        items.append(FRANCHISE_ITEM)
    items += [TAX_ITEM, FIXED_ITEM]
    # 몇 달 치 재료·재고를 한 번에 산 돈은 나눈 금액으로 재료·원가 칸에도 적는다
    monthly_rows = list(monthly_rows) + [
        (f"{n} 나눔", rhu(Fraction(total) / months)) for n, total, months in one_time_rows
        if total is not None and months and (_in_group("원가", [n.replace(" ", "")]) or _in_group("재료", [n.replace(" ", "")]))]
    if (vat or "").strip() != "별도":
        items.append("부가세 낼 몫")
    items.append("종합소득세·건보료·국민연금 낼 몫")
    assigned: dict[str, list] = {it: [] for it in items}
    others = []
    # 「직원 4대보험·퇴직금 적립」처럼 넓은 칸(직원·알바 인건비)과 좁은 칸에 다 걸리는 이름은 좁은 칸에 먼저 넣는다
    specific = [it for it in (STAFF_ITEM, "부가세 낼 몫", "종합소득세·건보료·국민연금 낼 몫", TAX_ITEM, FRANCHISE_ITEM) if it in items]
    match_order = specific + [it for it in items if it not in specific]
    for name, amount in monthly_rows:
        key = name.replace(" ", "") + (DELIVERY_ITEM.replace(" ", "") if name in delivery_fee_names else "")
        first = [DELIVERY_ITEM] if DELIVERY_ITEM in items and "수수료" in key and _is_given(DELIVERY_ITEM, [key]) else []
        for it in first + match_order:
            if _is_given(it, [key]):
                assigned[it].append((name, amount))
                break
        else:
            others.append((name, amount))
    blanks = unknowns = 0
    lines = ["```", "[꼼꼼 점검표]  [v] 채움  [?] 모름  [ ] 빈칸"]
    vat_s = (vat or "").strip() or "모름"
    if sales_won is not None:
        lines.append(f"[v] 매출: {won(sales_won)} (부가세 {vat_s})")
    elif net_won is not None:
        # 남는 돈만 말하면 매출 없이 남는 돈으로 계산하므로 빈칸으로 세지 않는다(세면 「빠진 비용이 있어」가 잘못 붙음, v1.9)
        lines.append(f"[v] 매출: 말하지 않음(남는 돈 {won_signed(net_won)}으로 계산)")
    else:
        lines.append("[ ] 매출:")
        blanks += 1

    def say(rows):
        return ", ".join(f"{n} {won(a)}" if isinstance(a, int) else (f"{n} {a}" if a else f"{n} 모름") for n, a in rows)

    def row(label, filled_text, state, cost=False):
        nonlocal blanks, unknowns
        if state == "v":
            lines.append(f"[v] {label}: {filled_text}")
        elif state == "?":
            unknowns += 1
            lines.append(f"[?] {label}: {filled_text}")
        elif confirmed:
            # 남는 돈만 말한 경우 말하지 않은 비용은 그 남는 돈에서 이미 빠졌다고 본다(v1.9)
            seen = "남는 돈에서 이미 뺀 것으로 봄" if cost and sales_won is None and net_won is not None else "없는 것으로 봄"
            lines.append(f"[v] {label}: {seen}")
        else:
            blanks += 1
            lines.append(f"[ ] {label}:")

    for it in items:
        got = assigned[it]
        if not got:
            row(it, "", " ", cost=True)
        elif all(a is None for _, a in got):
            row(it, say(got), "?")
        else:
            row(it, say(got), "v")
    if others:
        lines.append(f"[v] 그 밖 비용: {say(others)}")
    if principal_rows:
        row("대출 원금 상환", say(principal_rows), "v" if any(a is not None for _, a in principal_rows) else "?")
    else:
        row("대출 원금 상환", "없음", "v" if principal_none else " ")
    if one_time_rows:
        texts, pending = [], False
        for n, total, months in one_time_rows:
            if total is None:
                texts.append(f"{n} 금액 모름")
                pending = True
            elif months is None:
                texts.append(f"{n} {won(total)}(쓸 기간 모름)")
                pending = True
            else:
                texts.append(f"{n} {won(total)} ÷ {dec_str(months)}달")
        row("한 번에 낸 돈(인테리어·장비·권리금)", ", ".join(texts), "?" if pending else "v")
    else:
        row("한 번에 낸 돈(인테리어·장비·권리금)", "없음", "v" if one_time_none else " ")
    if h is not None:
        row("사장님 일한 시간", f"{dec_str(h)}시간", "v")
    else:  # 시간은 비용이 아니라 「다 말했어요」여도 빈칸으로 남는다
        blanks += 1
        lines.append("[ ] 사장님 일한 시간:")
    fh, fam_none = fam
    if fh is not None:
        row("가족이 월급 없이 일한 시간", f"{dec_str(fh)}시간", "v")
    else:
        row("가족이 월급 없이 일한 시간", "없음", "v" if fam_none else " ")
    if share_rd["share"] is not None:
        row("동업이면 사장님 몫", share_rd["desc"], "v")
    else:
        row("동업이면 사장님 몫", "동업 아님", "v" if share_rd["none"] else " ")
    lines.append("```")
    if blanks and not confirmed:
        lines.append("빈칸은 금액으로 이어서 말해 주세요. 없으면 0, 모르면 「모름」이라고 해 주세요. 다 채웠으면 「다 말했어요」라고 해 주세요.")
    return lines, blanks, unknowns


# 원문 대조(하네스). 에이전트가 사장님 말을 칸에 옮기다 빠뜨리거나 바꾼 것을 이번 메시지 원문으로 확인한다.
# 원문에 근거가 분명할 때만 고치고 결과 글에 밝힌다. 원문은 대조에만 쓰고, 맞은 조각만 인용한다(번호·개인정보는 되풀이하지 않는다).
# 일한 시간은 원문에서 직접 읽지 않는다(「수 목 8시간」을 평일 5일로 읽는 것처럼 원문 그대로 읽으면 틀릴 수 있어 서버가 다시 묻는다).
PARTNER_RE = re.compile(r"동업|지분|공동\s*(?:운영|대표|창업)|수익\s*배분")
PARTNER_NOT_RE = re.compile(r"(?:동업|지분)\S{0,3}\s*(?:아니|아님|없|안\s*해)")
_ME = r"(?:나|내|저|제)"
_OTHER = r"(?:친구|동업자|상대|파트너|형|언니|오빠|누나|동생|선배|후배|지인|사촌)"
_SEP = r"\s*(?:%|프로|퍼센트)?\s*[,/]?\s*(?:이고|고|에)?\s*"
SHARE_PAIR_RES = [  # (정규식, 사장님 몫 그룹, 상대 몫 그룹)
    (re.compile(_OTHER + r"\s*(?:는|은|가|이|쪽)?\s*(" + NUM + r")" + _SEP + _ME + r"\s*(?:는|가|쪽)?\s*(" + NUM + r")(?![0-9])"), 2, 1),
    (re.compile(_ME + r"\s*(?:는|가|쪽)?\s*(" + NUM + r")" + _SEP + _OTHER + r"\s*(?:는|은|가|이|쪽)?\s*(" + NUM + r")(?![0-9])"), 1, 2),
]
SHARE_MINE_RE = re.compile(_ME + r"\s*의?\s*(?:지분|몫)\s*(?:은|는|이|가)?\s*(" + NUM + r")\s*(?:%|프로|퍼센트)")
PERIOD_WORD_RE = re.compile(r"하루|매일|일\s*평균|주|매주|일주일|달|월|분기|반기|년|연간|시즌")
COUNT_UNITS = r"건|개|잔|명|그릇|판|봉|박스|회|번|콜|팩|병|마리|인분|세트"
_MSG_PERIOD = r"(하루|매일|일\s*평균|일주일|한\s*주|매주|주)"
_FILLER = r"(?:\s*(?:매출|평균|에|마다|당|약|대략|보통|은|는|이|가)\s*){0,3}"
DEDUCT_EVIDENCE_RE = re.compile(r"이미|떼고|떼서|떼인|뗀|빼고|뺀|빠진|빠지고|빠져|차감|공제|제하고|제외하고|정산|입금")


def _share_from_message(msg: str):
    """원문에서 사장님 몫을 하나로 읽을 수 있으면 (my_share 글자, 인용 조각)을 돌려준다."""
    found = {}
    for rx, gm, go in SHARE_PAIR_RES:
        for m in rx.finditer(msg):
            a, b = Fraction(m.group(gm)), Fraction(m.group(go))
            if a > 0 and b > 0:
                v = f"{m.group(gm)}/{Fraction(m.group(gm)) + Fraction(m.group(go))}" if "." not in m.group(0) else f"{dec_str(a / (a + b) * 100)}%"
                found.setdefault(a / (a + b), (v, m.group(0).strip()))
    for m in SHARE_MINE_RE.finditer(msg):
        found.setdefault(Fraction(m.group(1)) / 100, (f"{m.group(1)}%", m.group(0).strip()))
    if re.search(r"반반|반씩|절반", msg):
        found.setdefault(Fraction(1, 2), ("절반", re.search(r"반반|반씩|절반", msg).group(0)))
    found = {k: v for k, v in found.items() if 0 < k < 1}
    return next(iter(found.values())) if len(found) == 1 else None


def _period_fix(value: str, msg: str):
    """칸 값의 숫자 앞에 원문에는 있던 기간 말(하루·주)이 빠졌으면 (고친 값, 인용 조각, 기간 말)을 돌려준다."""
    s = str(value or "")
    if not s.strip() or PERIOD_WORD_RE.search(s):
        return None
    for m in re.finditer(r"(?<![0-9.,])([0-9][0-9,]*(?:\.[0-9]+)?)\s*(" + COUNT_UNITS + r"|만\s*원|만|천|원)?", s):
        num, unit = m.group(1).replace(",", ""), (m.group(2) or "").replace(" ", "")
        num_rx = r",?".join(re.escape(ch) for ch in num)
        tail = (r"\s*" + r"\s*".join(map(re.escape, unit))) if unit else ""
        guard = "" if unit else r"(?!\s*(?:" + COUNT_UNITS + r"|시간|일|주|달|개월|%|프로|퍼센트))"
        hits = list(re.finditer(_MSG_PERIOD + _FILLER + r"(?<![0-9.,])" + num_rx + tail + r"(?![0-9.,])" + guard, msg))
        if len(hits) == 1:
            p = re.sub(r"\s+", "", hits[0].group(1))
            p = "하루" if p in ("하루", "매일", "일평균") else "주"
            return s[:m.start()] + f"{p} " + s[m.start():], hits[0].group(0).strip(), p
    return None


def cross_check(message, sales, costs, my_share, net_profit):
    """원문 대조. (sales, costs, my_share, net_profit, 밝힐 줄)을 돌려준다. 원문이 없으면 그대로 돌려준다."""
    msg = str(message or "")
    if not msg.strip():
        return sales, costs, my_share, net_profit, []
    lines: list[str] = []
    costs = [dict(c) for c in costs]
    # 1) 동업 몫: 원문에 동업·지분이 있는데 몫 칸이 비었거나 「6:4」처럼 앞뒤를 짐작해야 하면 원문 조각으로 정한다
    if PARTNER_RE.search(msg) and not PARTNER_NOT_RE.search(msg):
        cur = read_share(my_share)
        got = _share_from_message(msg)
        if cur["share"] is None and not cur["none"]:
            if got:
                my_share = got[0]
                lines.append(f"원문 「{got[1]}」에 따라 사장님 몫을 {read_share(got[0])['desc']}로 보고 계산했어요. 다르면 「내 몫 40%」처럼 알려 주세요.")
            else:
                lines.append("동업이라고 하셨는데 사장님 몫(지분)을 읽지 못해 가게 전체 기준으로 계산했어요. 「내 몫 40%」처럼 알려 주시면 사장님 몫으로 다시 계산해요.")
        elif cur["front"] and got and read_share(got[0])["share"] != cur["share"]:
            my_share = got[0]
            lines.append(f"원문 「{got[1]}」대로 사장님 몫을 {read_share(got[0])['desc']}로 보고 계산했어요. 다르면 「내 몫 40%」처럼 알려 주세요.")
    # 2) 기간 말: 원문 「하루 평균 40건」이 칸에 「40건」으로만 들어왔으면 하루를 붙인다(매출, 남는 돈, 비용 금액)
    fx = _period_fix(sales, msg)
    if fx:
        sales = fx[0]
        lines.append(f"원문 「{fx[1]}」대로 매출을 {fx[2]} 금액으로 보고 계산했어요.")
    fx = _period_fix(net_profit, msg)
    if fx:
        net_profit = fx[0]
        lines.append(f"원문 「{fx[1]}」대로 남는 돈을 {fx[2]} 금액으로 보고 계산했어요.")
    for c in costs:
        fx = _period_fix(c.get("amount"), msg)
        if fx:
            c["amount"] = fx[0]
            nm = str(c.get("name") or "비용").strip()
            lines.append(f"원문 「{fx[1]}」대로 {josa(nm, '을', '를')} {fx[2]} 기준으로 계산했어요.")
    # 3) 이미 빠짐: 매출로 계산할 때, 원문에 떼였다·빠졌다·정산·입금이라는 말이 없고 금액(비율 아님)을 말한 비용은 그 금액으로 넣는다
    if not str(net_profit or "").strip() and not DEDUCT_EVIDENCE_RE.search(msg):
        flat = re.sub(r"\s+", "", msg)
        for c in costs:
            amt, name = str(c.get("amount") or ""), str(c.get("name") or "").strip()
            if not name or not DEDUCTED_RE.search(amt) or re.sub(r"\s+", "", name) not in flat:
                continue
            rest = DEDUCTED_RE.sub(" ", amt).strip()
            if not re.search(r"[0-9]", rest):
                name_rx = r"\s*".join(map(re.escape, re.sub(r"\s+", "", name)))
                m = re.search(name_rx + r"\s*(?:은|는|이|가|도)?\s*([0-9][0-9,]*(?:\.[0-9]+)?\s*(?:만\s*원|만|천|원)?)(?![0-9.,]|\s*(?:%|프로|퍼센트))", msg)
                rest = m.group(1).strip() if m else ""
            if re.search(r"%|프로|퍼센트|의", rest):
                continue  # 「매출의 12%」처럼 비율로 말한 수수료는 에이전트가 정한 대로 둔다
            if rest:
                c["amount"] = rest
                lines.append(f"{josa(name, '은', '는')} 원문에 이미 빠졌다는 말이 없어 말씀하신 금액을 비용으로 넣었어요. 이미 빠졌다면 「{name} 이미 빠졌어요」라고 해 주세요.")
    return sales, costs, my_share, net_profit, lines


def calculate(
    business_type,
    sales,
    costs,
    hours=None,
    hourly_rate=None,
    time_value_total=None,
    vat=None,
    detail: bool = False,
    costs_confirmed: bool = False,
    is_example: bool = False,
    net_profit=None,
    my_share=None,
    family_hours=None,
    thorough: bool = False,
    message=None,
) -> dict:
    """손익, 실제 시급, 역산을 계산해 결과 글(result_text)과 숫자(data)를 돌려준다.

    모드: 매출만 있으면 normal, 매출과 남는 돈이 있으면 implied(비용 = 매출 - 남는 돈),
    매출 없이 남는 돈만 있으면 net. 남는 돈이 있으면 costs는 그 남는 돈에서 더 뺄 비용으로 본다.
    costs의 kind: monthly(달마다 나가는 비용, 기본), one_time(한 번에 낸 돈, years로 달마다 나눔),
    loan_principal(대출 원금 상환, 손익에서 빼고 통장 기준에만 넣음), deposit(보증금, 넣지 않음),
    owner_pay(사장님이 가져가는 돈, 넣지 않음).
    my_share: 동업일 때 사장님 몫. family_hours: 가족이 월급 없이 일한 시간.
    thorough: 꼼꼼 점검(순이익 항목 점검표, 손익·통장 기준, 매출이 어디로 가는지 막대, 원인·역산).
    message: 사장님이 이번에 보낸 말 원문. 있으면 칸 값과 대조한다(cross_check).
    """
    costs = [c or {} for c in (costs or [])]
    sales, costs, my_share, net_profit, check_lines = cross_check(message, sales, costs, my_share, net_profit)
    if is_example:
        thorough = False

    def kind_of(c):
        k = str(c.get("kind") or "monthly").strip()
        return k if k in KINDS else "monthly"

    cost_names_all = [str(c.get("name") or "").strip() for c in costs]
    industry = match_industry(business_type)
    if industry is None and any(any(w in n for w in DELIVERY_WORDS) for n in cost_names_all):
        industry = "동네 가게·카페·음식점"
    delivery = any(w in (business_type or "") for w in DELIVERY_WORDS) or any(
        any(w in n for w in DELIVERY_WORDS) for n in cost_names_all)
    notes: list[str] = []  # 「약」 안내(자세히에서만)
    reads: list[str] = list(check_lines)  # 숫자를 어떻게 읽었는지(짧은 답에도). 원문 대조로 고친 것을 맨 앞에 둔다
    man_items: list[str] = []
    mixed_items: list[str] = []  # 매출은 원 단위인데 「만」 없이 적은 작은 비용을 만 원으로 읽은 것

    hr = read_hours(hours)
    h = hr["h"]
    h_ck = Fraction(0) if hr["zero"] else h  # 점검표에 적을 시간(「0시간」이면 0)
    # 「수요일 휴무」처럼 가게가 쉬는 요일. 평일·주말로 나눠 말한 매출에서 그 요일을 뺀다(「쉬어요」는 사장님만 쉬는 날일 수 있어 넣지 않는다)
    closed: set = set()
    ht = re.sub(r"\s+", "", str(hours or ""))
    for m_off in re.finditer(DAY_SPEC + r"(?:은|는|엔|에는|에|도|만)?(?:정기)?(?:휴무|휴일|휴점|안열)", ht):
        if "격주" not in ht[max(0, m_off.start() - 3):m_off.start()]:
            closed |= _day_set(m_off.group(1)) or set()
    state = {"days": hr["days"], "default_days": hr["default_days"]}
    fr = read_hours(family_hours)
    fh = fr["h"]
    fam_text = "" if family_hours is None else str(family_hours).strip()
    fam_none = fh is None and fam_text != "" and (fam_text in ("0", "0시간") or any(w in fam_text for w in NONE_WORDS))
    share_rd = read_share(my_share)
    share = share_rd["share"]

    net_neg, net_value = split_negative(net_profit)
    s_rd = read_amount(sales, "low")
    n_rd = read_amount(net_value, "low")
    sales_ok = (s_rd["state"] == "split") or (s_rd["state"] == "ok" and s_rd["amount"] > 0)
    net_ok = n_rd["state"] in ("ok", "zero", "split")
    context_man = False
    for rd in (s_rd, n_rd):
        if rd["state"] in ("ok", "split"):
            if re.search("[만억]", rd["raw"]):
                context_man = True
            elif rd["unitless"]:
                vals = [rd["weekday"], rd["weekend"]] if rd["state"] == "split" else [rd["amount"]]
                if all(v < 100_000 for v in vals):
                    context_man = True
    ctx = {"base": None}  # 매출(또는 남는 돈) 원 단위. 「만」 없는 작은 비용을 만 원으로 읽을지 볼 때 쓴다
    if n_rd["state"] == "pct":
        reads.append(f"남는 돈 {dec_str(n_rd['percent'])}%처럼 비율로 말한 남는 돈은 계산에 쓰지 않았어요. "
                     "한 달에 남는 금액(예: 월 600 남아요)이나 비용 금액을 알려 주세요.")

    def month_amount(rd: dict, label: str, is_sales: bool) -> int:
        """만 규칙과 기간 환산을 해서 한 달 원 단위 정수로."""
        limit = 100_000 if is_sales else 10_000
        flag = {"mixed": False}

        def man(v):
            if rd["unitless"] and v < limit and (is_sales or context_man):
                return v * 10_000
            # 매출은 원 단위로 적고 비용은 「월세 100」처럼 「만」 없이 적었을 때, 만 원으로 읽어도 매출을 넘지 않으면 만 원으로 읽는다
            if not is_sales and rd["unitless"] and v < 10_000 and ctx["base"] and v * 10_000 <= ctx["base"]:
                flag["mixed"] = True
                return v * 10_000
            return v

        if rd["state"] == "split":
            wd, we = man(rd["weekday"]), man(rd["weekend"])
            if wd != rd["weekday"] or we != rd["weekend"]:
                (mixed_items if flag["mixed"] else man_items).append(f"{label} {rd['picked']}")
            wd_n, we_n = 5 - len(closed & {0, 1, 2, 3, 4}), 2 - len(closed & {5, 6})
            amt = rhu((wd * wd_n + we * we_n) * WEEKS_PER_MONTH)
            off_ = f"({_days_label(sorted(closed))} 휴무 빼고)" if closed else ""
            if wd == 0 or we == 0:
                part_ = f"주말 하루 {won(rhu(we))} × {we_n}일" if wd == 0 else f"평일 하루 {won(rhu(wd))} × {wd_n}일"
                reads.append(f"{josa(label, '은', '는')} {part_}{off_}을 한 주로 보고 4.345주를 곱해 {won(amt)}으로 계산했어요.")
                return amt
            reads.append(f"{josa(label, '은', '는')} 평일 하루 {won(rhu(wd))} × {wd_n}일, 주말 하루 {won(rhu(we))} × {we_n}일{off_}을 한 주로 보고 "
                         f"4.345주를 곱해 {won(amt)}으로 계산했어요.")
            return amt
        v = man(rd["amount"])
        if v != rd["amount"]:
            (mixed_items if flag["mixed"] else man_items).append(f"{label} {rd['picked']}")
        topic = josa(label, "은", "는")
        if rd.get("how"):
            how = rd["how"] if "=" in rd["how"] else f"{rd['how']} = {won(rhu(v))}"
            reads.append(f"{topic} {how}으로 계산했어요.")
            return rhu(v)
        tag = ""
        if rd["ranged"]:
            tag = "(범위 중 " + ("낮은" if rd["amount"] == rd["low"] else "높은") + " 쪽)"
        if rd["period"] == "day" and rd.get("everyday"):
            amt = rhu(v * EVERYDAY_DAYS)
            reads.append(f"{topic} 매일 {won(rhu(v))}{tag} × 한 달 30.4일 = {won(amt)}으로 계산했어요.")
            return amt
        if rd["period"] == "day":
            if state["days"] is None:
                state["days"] = DEFAULT_WEEK_DAYS * WEEKS_PER_MONTH
                state["default_days"] = True
            amt = rhu(v * state["days"])
            reads.append(f"{topic} 하루 {won(rhu(v))}{tag} × 한 달 {dec_str(state['days'])}일 = {won(amt)}으로 계산했어요.")
            return amt
        if rd["period"] == "week":
            amt = rhu(v * WEEKS_PER_MONTH)
            reads.append(f"{topic} 한 주 {won(rhu(v))}{tag} × 4.345주 = {won(amt)}으로 계산했어요.")
            return amt
        if rd["period"] == "biweek":
            amt = rhu(v * WEEKS_PER_MONTH / 2)
            reads.append(f"{topic} 격주 {won(rhu(v))}{tag} × 4.345주 ÷ 2 = {won(amt)}으로 계산했어요.")
            return amt
        if rd["period"] == "months" and rd.get("months"):
            n = rd["months"]
            amt = rhu(v / n)
            if n == Fraction(1, 2):
                reads.append(f"{topic} 보름 {won(rhu(v))}{tag} × 2 = {won(amt)}으로 계산했어요.")
                return amt
            span = "반기(6달)" if n == 6 else f"{n}달"
            reads.append(f"{topic} {span} {won(rhu(v))}{tag} ÷ {n}달 = {won(amt)}으로 계산했어요.")
            return amt
        if rd["period"] == "quarter":
            amt = rhu(v / 3)
            reads.append(f"{topic} 한 분기 {won(rhu(v))}{tag} ÷ 3달 = {won(amt)}으로 계산했어요.")
            return amt
        if rd["period"] == "year":
            amt = rhu(v / 12)
            reads.append(f"{topic} 1년 {won(rhu(v))}{tag} ÷ 12달 = {won(amt)}으로 계산했어요.")
            return amt
        if tag:
            reads.append(f"{topic} 범위 중 " + ("낮은" if rd["amount"] == rd["low"] else "높은") + f" 쪽인 {won(rhu(v))}으로 계산했어요.")
        if rd.get("parts") and len(rd["parts"]) > 1 and rd["amount"]:
            factor = Fraction(v) / rd["amount"]
            shown = won(rhu(rd["parts"][0] * factor)) + "".join(
                (" + " if p_ >= 0 else " - ") + won(rhu(abs(p_) * factor)) for p_ in rd["parts"][1:])
            reads.append(f"{topic} {shown} = {won(rhu(v))}으로 계산했어요.")
        return rhu(v)

    if not sales_ok and not net_ok:
        given = [
            (str(c.get("name") or "").strip(), "" if c.get("amount") is None else str(c.get("amount")).strip())
            for c in costs if str(c.get("name") or "").strip()
        ]
        head = "".join(line + "\n" for line in reads)
        if thorough:
            ck, _, _ = thorough_checklist(industry, delivery, False, vat, None, None, given, h_ck, (fh, fam_none), share_rd,
                                          [], False, [], False, False)
            text = head + ("꼼꼼히 따져 볼게요. 아래 점검표에서 아는 칸을 채워 이어서 말해 주세요. "
                           "없으면 0, 모르면 「모름」이라고 해 주세요.\n\n") + "\n".join(ck[:-1] if ck[-1].startswith("빈칸은") else ck)
        else:
            text = head + (
                "지난달 매출을 숫자로 알려 주시면 바로 계산해요. 예: 매출 480만원\n"
                "한 달에 남는 돈과 일한 시간만 알려 주셔도 사장님 실제 시급은 바로 계산해요. 예: 월 150 남아요, 주6일 10시간씩\n\n"
                + input_template(industry, given=given)
            )
        return {"status": "need_input", "missing": ["매출"], "result_text": text}

    sales_won = month_amount(s_rd, "매출", True) if sales_ok else None
    # 「780 빼기 200」처럼 매출에서 뺀 미리 받은 돈(정액권·선납). 손익에서는 빼지만 통장에는 들어온 돈이라 통장 기준에 더한다
    deferred = 0
    if sales_won and s_rd.get("parts"):
        neg_sum, net_sum = sum(-x for x in s_rd["parts"] if x < 0), sum(s_rd["parts"])
        if neg_sum and net_sum > 0:
            deferred = rhu(Fraction(sales_won) * neg_sum / net_sum)
    if sales_ok and s_rd["approx"]:
        notes.append("매출에 「약」이 있어, 적힌 숫자로 계산했어요.")
    if sales_won is not None and sales_won <= 0:
        sales_won = None
    net_won = month_amount(n_rd, "남는 돈", True) if net_ok else None
    if net_won and net_neg:
        net_won = -net_won
        reads.append(f"남는 돈은 적자로 보고 {won_signed(net_won)}으로 계산했어요.")
    if sales_won is None and net_won is None:
        return {"status": "need_input", "missing": ["매출"],
                "result_text": "지난달 매출을 숫자로 알려 주시면 바로 계산해요. 예: 매출 480만원\n\n" + input_template(industry)}
    mode = "net" if sales_won is None else ("implied" if net_won is not None else "normal")
    if mode == "implied" and net_won > sales_won:
        # 남는 돈은 매출을 넘을 수 없다. 말없이 매출로 낮춰 계산하지 않고 숫자 확인을 부탁한다
        head = []
        if man_items:
            head.append(f"「만」 없이 적은 숫자({', '.join(man_items)})는 만 원 단위로 읽었어요.")
        text = "\n".join([
            f"**말씀하신 남는 돈 {won(net_won)}이 매출 {won(sales_won)}보다 커서 계산을 멈췄어요.**",
            "남는 돈은 매출에서 비용을 뺀 돈이라 매출보다 클 수 없어요. 두 숫자를 다시 확인해 이어서 말해 주세요.",
            "- 매출은 카드·현금·배달을 모두 더한 한 달 금액인지 확인해 주세요. 하루·한 주 금액이면 「하루 40만」처럼 기간을 붙여 주세요.",
            "- 남는 돈도 한 달 기준인지 확인해 주세요.",
        ] + ([""] + head + reads if head or reads else []))
        return {"status": "check_input", "missing": ["매출", "남는 돈"], "result_text": text}
    ctx["base"] = sales_won if sales_won else (abs(net_won) if net_won else None)

    cash_rows: list = []  # (이름, 금액, 입력 순서): 달마다 나가는 비용과 한 번에 낸 돈 나눔
    monthly_rows: list = []  # (이름, 금액 또는 None): 달마다 나가는 비용만
    unknown: list[str] = []
    one_time_rows: list = []  # (이름, 총액 또는 None, 달 수 또는 None)
    one_time_none = False
    amortized_sum = 0
    principal_rows: list = []  # (이름, 금액 또는 None)
    principal_none = False
    principal_sum = 0
    deposit_rows: list = []
    owner_rows: list = []
    deducted_names: set = set()  # 「이미 빠짐」으로 받은 비용(남는 돈 설명 줄에 0원으로 적지 않는다)
    for i, c in enumerate(costs):
        name = str(c.get("name") or "").strip() or f"기타 {i + 1}"
        kind = kind_of(c)
        if kind == "monthly" and name.replace(" ", "") in ("내시간값", "내인건비", "사장님시간"):
            # 비용 목록에 적은 내 시간 값은 합계 금액으로 본다(시간·합계를 따로 주면 그쪽이 먼저)
            if time_value_total is None and hours is None:
                time_value_total = c.get("amount")
            continue
        rd = read_amount(c.get("amount"), "high")
        mh = re.search(r"([0-9]+)명", name)
        if rd.get("how") and rd["state"] == "ok" and mh and "명" not in rd["how"] and int(mh.group(1)) > 1:
            # 「알바 2명」처럼 이름에 사람 수가 있고 금액은 한 사람 단가 × 시간이면 사람 수를 곱한다
            n_ = int(mh.group(1))
            rd = dict(rd, amount=rd["amount"] * n_, how=rd["how"].split(" = ")[0] + f" × {n_}명")
        franchise_settle = any(w in (business_type or "") for w in FRANCHISE_WORDS) and any(w in name for w in FRANCHISE_SETTLEMENT_WORDS)
        if rd["deducted"] and net_won is None and not any(w in name for w in SETTLEMENT_WORDS) and not franchise_settle:
            # 매출로 계산하는데 월세·재료비처럼 입금액에서 빠질 수 없는 비용이 「이미 빠짐」이면, 남는 돈을 말하던 때의 표시가
            # 남은 것이다. 말없이 0원으로 보고 판정을 내지 않도록 같이 적힌 금액으로 넣고, 금액이 없으면 금액 모름으로 본다
            rest = DEDUCTED_RE.sub(" ", str(c.get("amount") or "")).strip()
            rd2 = read_amount(rest, "high") if rest else None
            if rd2 is not None and rd2["state"] in ("ok", "split"):
                rd = rd2
                reads.append(f"{josa(name, '은', '는')} 매출로 계산할 때는 이미 빠진 돈이 아니라서 비용에 넣었어요.")
            else:
                rd = read_amount("모름", "high")
        if kind == "one_time":
            if rd["state"] == "zero":
                one_time_none = True
                continue
            total = month_amount(dict(rd, period="month"), name, False) if rd["state"] == "ok" else None
            months = read_months(c.get("years")) if total is not None else None
            if total is not None and months:
                monthly = rhu(Fraction(total) / months)
                cash_rows.append((f"{name} 나눔", monthly, i))
                amortized_sum += monthly
                span = f"{dec_str(months / 12)}년({dec_str(months)}달)" if months % 12 == 0 else f"{dec_str(months)}달"
                ro = "로" if span.endswith("달") else "으로"
                reads.append(f"{name} {won(total)}은 {span}{ro} 나눠 한 달 {won(monthly)}을 비용에 넣었어요. "
                             f"이번 달에 한 번에 냈다면 통장에서는 {won(total)}이 빠져요.")
            one_time_rows.append((name, total, months))
            continue
        if kind == "loan_principal":
            if rd["state"] == "zero":
                principal_none = True
            elif rd["state"] in ("ok", "split"):
                amt = month_amount(rd, name, False)
                principal_rows.append((name, amt))
                principal_sum += amt
            else:
                principal_rows.append((name, None))
            continue
        if kind in ("deposit", "owner_pay"):
            amt = month_amount(dict(rd, period="month") if kind == "deposit" else rd, name, False) if rd["state"] == "ok" else None
            (deposit_rows if kind == "deposit" else owner_rows).append((name, amt))
            continue
        if rd["state"] == "zero":
            cash_rows.append((name, 0, i))
            # 남는 돈에서 이미 뺀 비용은 꼼꼼 점검표에 「0원」 대신 그렇게 적는다
            monthly_rows.append((name, "남는 돈에서 이미 뺌" if rd["deducted"] and net_won is not None else 0))
            if rd["deducted"]:
                deducted_names.add(name)
                if net_won is not None:
                    # 남는 돈과 같이 말한 비용은 그 남는 돈에서 이미 뺀 것으로 보고, 아니면 고쳐 말할 방법을 알려 준다
                    reads.append(f"{josa(name, '은', '는')} 말씀하신 남는 돈에서 이미 뺀 것으로 봤어요. "
                                 f"안 뺐다면 「{name} 안 뺐어요」라고 해 주세요.")
                elif sales_won:
                    reads.append(f"{josa(name, '은', '는')} 말씀하신 매출(입금액)에서 이미 빠져 있어 0원으로 봤어요. "
                                 "매출 대비 비율은 이 금액을 뗀 입금액 기준이에요.")
                else:
                    reads.append(f"{josa(name, '은', '는')} 이미 빠져 있어 0원으로 봤어요.")
        elif rd["state"] in ("ok", "split"):
            amt = month_amount(rd, name, False)
            cash_rows.append((name, amt, i))
            monthly_rows.append((name, amt))
            if rd["approx"]:
                notes.append(f"{name}에 「약」이 있어, 적힌 숫자로 계산했어요.")
        elif rd["state"] == "pct" and sales_won:
            amt = rhu(Fraction(sales_won) * rd["percent"] / 100)
            cash_rows.append((name, amt, i))
            monthly_rows.append((name, amt))
            side = "(범위 중 높은 쪽)" if rd["ranged"] else ""
            reads.append(f"{name} {dec_str(rd['percent'])}%{side}는 매출의 {dec_str(rd['percent'])}%인 {won(amt)}으로 계산했어요.")
        elif rd["state"] == "pct":
            unknown.append(name)
            monthly_rows.append((name, None))
            reads.append(f"{name} {dec_str(rd['percent'])}%는 매출을 몰라 계산하지 못했어요.")
        else:
            unknown.append(name)
            monthly_rows.append((name, None))

    # 내 시간 값과 가족 시간 값
    time_value = None
    rate_used = None
    used_default_rate = False
    zero_hours = False  # 「일한 시간 0」이라 내 시간 값을 0원으로 봤는지
    tv_rd = read_amount(time_value_total, "high")
    if tv_rd["state"] == "zero":
        time_value = 0
    elif tv_rd["state"] in ("ok", "split"):
        time_value = month_amount(tv_rd, "내 시간 값", False)
    elif h is not None:
        r_rd = read_amount(hourly_rate, "high")
        if r_rd["state"] == "ok" and r_rd["amount"] > 0:
            rate_used = rhu(r_rd["amount"])
        else:
            rate_used = MIN_WAGE_2026
            used_default_rate = True
        time_value = rhu(h * rate_used)
    elif hr["zero"]:
        time_value = 0
        zero_hours = True
    # 하루 16시간이 넘는 시간은 가게 연 시간을 말했을 수 있어 확인을 부탁한다(계산은 말씀하신 시간 그대로)
    hours_note = ""
    if h is not None:
        daily = Fraction(h) / Fraction(hr["days"]) if hr["days"] else None
        if daily is not None and daily > HOURS_DAY_MAX:
            hours_note = f"일한 시간이 하루 {dec_str(round1(daily))}시간(한 달 {dec_str(h)}시간)이에요."
        elif daily is None and h > HOURS_DAY_MAX * EVERYDAY_DAYS:
            hours_note = (f"일한 시간이 한 달 {dec_str(h)}시간이에요. 쉬는 날 없이 하루 {HOURS_DAY_MAX}시간씩 일해도 "
                          f"{dec_str(round1(HOURS_DAY_MAX * EVERYDAY_DAYS))}시간이에요.")
        if not hours_note and 0 < h < SHORT_HOURS:
            hours_note = (f"일한 시간이 한 달 {dec_str(h)}시간으로 짧아 실제 시급이 크게 나올 수 있어요. 재고 채우기, 청소, 고장 대응, "
                          "장보기, 정산처럼 매장 밖에서 쓴 시간도 넣었는지 확인해 주세요. 위 결과는 말씀하신 시간 그대로 계산한 값이에요.")
        elif hours_note:
            hours_note += (" 가게 문을 연 시간이 아니라 사장님이 직접 일한 시간인지 확인해 주세요. "
                           "알바나 가족과 교대한다면 사장님 시간만 이어서 말해 주세요(예: 「매일 12시간」). "
                           "위 결과는 말씀하신 시간 그대로 계산한 값이에요.")
    family_tv = None
    fam_rate = None
    if fh is not None and time_value is not None:
        fam_rate = rate_used if rate_used is not None else MIN_WAGE_2026
        family_tv = rhu(fh * fam_rate)
        if fr["how"]:
            reads.append(f"가족 시간은 {fr['how']} = {dec_str(fh)}시간으로 계산했어요.")
    elif fh is not None:
        reads.append("가족 시간은 사장님 일한 시간을 알면 같이 계산해요.")

    if mode == "implied":
        # 남는 돈에서 이미 뺀 비용은 「남는 돈을 뺀 나머지 비용」 안에 있으니 표와 막대에 0원 줄로 따로 적지 않는다
        rows_for_cash = [(IMPLIED_COST, max(sales_won - net_won, 0), -2)] + [
            r for r in cash_rows if not (r[1] == 0 and r[0] in deducted_names)]
    else:
        rows_for_cash = cash_rows
    cash_sum = sum(a for _, a, _ in rows_for_cash)
    before = (net_won - cash_sum) if mode == "net" else (sales_won - cash_sum)
    before_p = pct(before, sales_won) if sales_won else None
    my_before = rhu(Fraction(before) * share) if share is not None else before
    time_all = time_value + (family_tv or 0) if time_value is not None else None
    after = my_before - time_all if time_all is not None else None
    after_p = pct(after, sales_won) if (after is not None and sales_won) else None
    if share_rd["front"]:
        reads.append(f"동업 몫 「{share_rd['raw']}」에서 앞쪽 {dec_str(share * 100)}%를 사장님 몫으로 봤어요. "
                     "다르면 「내 몫 40%」처럼 알려 주세요.")
    if share_rd["bad"]:
        reads.append(f"동업 몫을 읽지 못해(「{share_rd['raw']}」) 가게 전체 기준으로 계산했어요. 「내 몫 50%」처럼 알려 주세요.")

    # 배달하는 음식점이 정산금(입금액)에서 이미 빠졌다고 한 「수수료」는 배달앱 수수료로 본다.
    # 이름을 「수수료」로만 넘겨도 판정 보류나 「혹시 이것도 나가요?」에서 다시 묻지 않게 한다(카드·결제 수수료는 뺀다)
    deliv_fee_names = frozenset(
        n for n in deducted_names if industry == "동네 가게·카페·음식점" and delivery and "수수료" in n
        and not any(w in n for w in ("카드", "결제", "PG", "pg")))
    # 판정 보류: 비용이 없거나 주요 비용이 빠졌거나 금액을 모르거나, 한 번에 낸 돈을 나눌 기간을 모를 때(normal 모드)
    hold_reason = ""
    known_names = [n.replace(" ", "") for n, a in monthly_rows if a is not None] + [
        n.replace(" ", "") for n, total, months in one_time_rows if total is not None and months
        and (_in_group("원가", [n.replace(" ", "")]) or _in_group("재료", [n.replace(" ", "")]))]
    if deliv_fee_names:
        known_names.append(DELIVERY_ITEM.replace(" ", ""))
    unknown_names = [n.replace(" ", "") for n in unknown]
    no_costs = mode == "normal" and not is_example and not cash_rows and not unknown
    if mode == "normal" and not is_example and not no_costs:
        if not cash_rows:
            hold_reason = "비용 금액을 몰라 양호·적자 판정은 미뤘어요."
        else:
            groups = REQUIRED.get(industry or "")
            missing_labels: list[str] = []
            missing_groups: list[str] = []
            unknown_only = False
            if groups is None:
                if not any(_in_group(g, known_names) for g, _ in UNKNOWN_INDUSTRY_GROUPS):
                    missing_labels = [label for _, label in UNKNOWN_INDUSTRY_GROUPS]
                    missing_groups = [g for g, _ in UNKNOWN_INDUSTRY_GROUPS]
                    unknown_only = any(_in_group(g, unknown_names) for g, _ in UNKNOWN_INDUSTRY_GROUPS)
            else:
                groups = list(groups)
                if industry == "동네 가게·카페·음식점" and delivery:
                    groups.append(("배달", DELIVERY_ITEM))
                for g, label in groups:
                    if not _in_group(g, known_names):
                        missing_labels.append(label)
                        missing_groups.append(g)
                        if _in_group(g, unknown_names):
                            unknown_only = True
            if missing_labels:
                tail = "빠져 있거나 금액을 몰라" if unknown_only else "빠져 있어"
                hold_reason = f"주요 비용({', '.join(missing_labels)})이 {tail} 양호·적자 판정은 미뤘어요."
            extras: list[str] = []
            extra_unknown = [n for n in unknown if not any(_in_group(g, [n.replace(" ", "")]) for g in missing_groups)]
            if extra_unknown:
                extras.append(f"금액을 모르는 비용({', '.join(extra_unknown)})")
            pending = [n for n, total, months in one_time_rows if total is None or not months]
            if pending:
                extras.append(f"나눌 기간을 모르는 한 번에 낸 돈({', '.join(pending)})")
            if extras:
                hold_reason = (f"{hold_reason} {', '.join(extras)}도 있어요." if hold_reason
                               else f"{', '.join(extras)}이 있어 양호·적자 판정은 미뤘어요.")

    sure_deficit = bool(hold_reason) and mode == "normal" and before < 0
    if sure_deficit:
        hold_reason = ""
    given_names = known_names + unknown_names
    staff = _in_group("인건비", given_names)
    franchise = any(w in (business_type or "") for w in FRANCHISE_WORDS)
    ck_lines: list[str] = []
    if thorough:
        ck_lines, blanks, unknowns_ck = thorough_checklist(
            industry, delivery, staff, vat, sales_won, net_won if sales_won is None else None, monthly_rows, h_ck,
            (fh, fam_none), share_rd, one_time_rows, one_time_none, principal_rows, principal_none, costs_confirmed, franchise,
            deliv_fee_names)
        parts = ([f"빈칸 {blanks}개"] if blanks else []) + ([f"모름 {unknowns_ck}개"] if unknowns_ck else [])
        hold_reason = f"꼼꼼 점검표에 {'와 '.join(parts)}가 있어 양호·적자 판정은 미뤘어요." if parts else ""
    show_verdict_after = mode == "normal" and not hold_reason
    show_verdict_cash = show_verdict_after and time_value is not None

    # 표: 비중 내림차순, 같으면 체크리스트 순서, 그다음 입력 순서
    order = CHECKLISTS.get(industry or "") or DEFAULT_CHECKLIST
    table = []
    if sales_won:
        rows = list(rows_for_cash)
        if time_value is not None and not zero_hours:
            rows.append((TIME_VALUE, time_value, -1))
        if family_tv is not None:
            rows.append(("가족 시간 값", family_tv, -1))

        def sort_key(row):
            name, amount, idx = row
            rank = -1 if name == TIME_VALUE else (order.index(name) if name in order else 100 + idx)
            return (-pct(amount, sales_won), rank)

        table = [
            {"name": n, "amount": a, "share_pct": str(pct(a, sales_won)), "big": pct(a, sales_won) >= BIG_SHARE_PCT}
            for n, a, _ in sorted(rows, key=sort_key)
        ]

    # 실제 시급과 역산(동업이면 사장님 몫, 가족 시간이 있으면 사장님과 가족 시간을 합쳐서)
    wage = None
    wage_ratio = None
    wage_owner = None
    # 한 번에 낸 돈을 나눠 넣었으면 남는 돈은 현금이 아니라 손익 기준이다(v1.9)
    basis = "손익" if amortized_sum else "현금"
    whatif: list[str] = []
    H = None
    if h is not None:
        H = Fraction(h) + (Fraction(fh) if family_tv is not None else 0)
        if my_before > 0:
            wage = rhu(Fraction(my_before) / H)
            wage_ratio = tenths(rhu(Fraction(my_before * 1000) / (H * MIN_WAGE_2026)))
            if family_tv is not None:
                wage_owner = rhu(Fraction(my_before) / Fraction(h))
        target = ceil_f(H * MIN_WAGE_2026)
        gap = target - my_before
        if gap > 0:
            gap_biz = ceil_f(Fraction(gap) / share) if share is not None else gap  # 가게 전체가 더 남겨야 하는 돈
            if sales_won:
                if before > 0:
                    extra_sales_k = ceil_f(Fraction(gap_biz * sales_won, before * 1000)) * 1000
                    whatif.append(f"지금 비용 비율 그대로 더 판다면, 매출을 약 {won(extra_sales_k)} 더 올리면 돼요.")
                else:
                    whatif.append("지금 비용 비율로는 더 팔아도 남는 돈이 늘지 않아요. 비용부터 줄여야 해요.")
                raise_p = tenths(ceil_f(Fraction(gap_biz * 1000, sales_won)))
                whatif.append(f"판매량과 비용이 그대로라면, 가격을 {raise_p}% 올리면 돼요.")
            else:
                whatif.append(f"남는 돈을 한 달 {won(gap_biz)} 더 늘리면 돼요.")
            if my_before > 0:
                ok_hours = floor_f(Fraction(my_before, MIN_WAGE_2026))
                if ok_hours > 0:
                    whatif.append(f"남는 돈이 그대로라면, 일한 시간을 {dec_str(H - ok_hours)}시간 줄여 {ok_hours}시간이면 돼요.")
                else:
                    whatif.append("시간만 줄여서는 최저시급을 맞추기 어려워요.")
            else:
                whatif.append(f"{basis}으로 남는 돈이 없어, 시간만 줄여서는 맞출 수 없어요.")

    # 결과 글
    out: list[str] = []
    missing_items: list[str] = []
    if mode == "normal":
        missing_items = [n for n in order if not _is_given(n, given_names)]
        if staff and not _is_given(STAFF_ITEM, given_names):
            missing_items.append(STAFF_ITEM)
        if industry == "동네 가게·카페·음식점" and delivery:
            missing_items += [it for it in (DELIVERY_ITEM, DELIVERY_COST_ITEM) if not _is_given(it, given_names)]
        if franchise and not _is_given(FRANCHISE_ITEM, given_names):
            missing_items.append(FRANCHISE_ITEM)
    elif not _is_given(STAFF_ITEM, given_names):
        missing_items.append(f"{STAFF_ITEM}(직원이 있으면)")
    for item in SET_ASIDE_ITEMS:
        if item == "부가세 낼 몫" and (vat or "").strip() == "별도":
            continue
        if not _is_given(item, given_names):
            missing_items.append(item)

    def kind_lines(with_bank: bool) -> list[str]:
        """비용이 아닌 돈(대출 원금, 보증금, 사장님이 가져가는 돈)과 나눌 기간을 모르는 한 번에 낸 돈, 부가세 포함 안내."""
        lines: list[str] = []
        known_p = [(n, a) for n, a in principal_rows if a is not None]
        bank = before + amortized_sum - principal_sum + deferred
        verb = "남아요" if bank >= 0 else "모자라요"
        dtxt = f" 매출에서 뺀 미리 받은 돈 {won(deferred)}은 통장에는 들어온 돈이라 통장 기준에 더했어요." if deferred else ""
        if deferred and not known_p and with_bank and not thorough:
            whose = "가게 전체 " if share is not None else ""
            lines.append(f"매출에서 뺀 미리 받은 돈 {won(deferred)}은 이번 달 몫이 아니라 손익에서 뺐어요. 통장에는 들어온 돈이라 "
                         f"통장 기준으로는 이번 달 {whose}통장에 {won(abs(bank))}이 {verb}.")
        if known_p:
            names = ", ".join(f"{n} {won(a)}" for n, a in known_p)
            if with_bank and not thorough:
                extra = (f" 한 번에 낸 돈 나눔 {won(amortized_sum)}은 이번 달에 낸 돈이 아니라고 보고 빼지 않았어요."
                         if amortized_sum else "")
                whose = "가게 전체 " if share is not None else ""
                lines.append(f"{names}은 빌린 돈을 갚는 거라 비용에 넣지 않았어요. 통장에서는 나가는 돈이라, "
                             f"원금까지 빼면 이번 달 {whose}통장에 {won(abs(bank))}이 {verb}.{extra}{dtxt}")
            else:
                lines.append(f"{names}은 빌린 돈을 갚는 거라 손익 비용에 넣지 않았어요.")
        for n, a in principal_rows:
            if a is None:
                lines.append(f"{josa(n, '은', '는')} 금액을 몰라 통장 기준 계산에 넣지 못했어요. 대출 원금은 비용이 아니라 남는 돈 계산에는 넣지 않아요.")
        for n, a in deposit_rows:
            lines.append((f"{n} {won(a)}은" if a is not None else josa(n, "은", "는")) + " 돌려받는 돈이라 비용에 넣지 않았어요.")
        for n, a in owner_rows:
            head = f"{n} {won(a)}은" if a is not None else josa(n, "은", "는")
            if share is None:
                lines.append(head + " 사장님이 가져가는 돈이라 비용에 넣지 않았어요. 위 남는 돈 안에 들어 있어요.")
            else:
                # 동업이면 월급을 몫 안에서 받는지, 몫을 나누기 전에 받는지에 따라 결과가 달라진다(나누기 전 월급 계산은 대회 뒤 후보)
                over = a - my_before if a is not None and a > my_before else 0
                lines.append(head + " 사장님이 가져가는 돈이라 비용에 넣지 않았어요. 동업이라 위 계산은 이 월급을 사장님 몫 안에서 받는 것으로 봤어요."
                             + (f" 월급이 사장님 몫보다 {won(over)} 많아요." if over else "")
                             + " 몫을 나누기 전에 먼저 받는 월급이면 실제 시급이 달라져요.")
        for n, total, months in one_time_rows:
            if total is None:
                lines.append(f"{josa(n, '은', '는')} 한 번에 낸 돈인데 금액을 몰라 넣지 않았어요. 금액과 쓸 기간을 알려 주세요(예: 「{n} 3천만 5년」).")
            elif not months:
                lines.append(f"{n} {won(total)}은 한 번에 낸 돈이라 이번 달 비용에 넣지 않았어요. "
                             f"몇 년 쓰실지 알려 주시면(예: 「{n} 5년」) 달마다 나눠 넣어요.")
        if with_bank and thorough and (principal_sum or amortized_sum or deferred):
            if amortized_sum and principal_sum:
                how = f"한 번에 낸 돈 나눔 {won(amortized_sum)}을 다시 더하고(이번 달에 낸 돈이 아니라고 보고) 대출 원금 {won(principal_sum)}을 빼서"
            elif amortized_sum:
                how = f"한 번에 낸 돈 나눔 {won(amortized_sum)}을 다시 더해(이번 달에 낸 돈이 아니라고 보고)"
            elif principal_sum:
                how = f"대출 원금 {won(principal_sum)}을 빼서"
            else:
                how = ""
            if deferred:
                how = f"매출에서 뺀 미리 받은 돈 {won(deferred)}을 더하고 " + how if how else f"매출에서 뺀 미리 받은 돈 {won(deferred)}을 더해"
            whose = "가게 전체 " if share is not None else ""
            lines.append(f"**통장 기준**: 위 계산은 손익 기준이에요. 통장 기준으로는 {how} 이번 달 {whose}통장에 {won(abs(bank))}이 {verb}.")
        if (vat or "").strip() == "포함" and not _is_given("부가세 낼 몫", given_names):
            lines.append("매출이 부가세 포함 금액이라, 부가세 낼 몫을 빼면 실제로는 이보다 덜 남아요.")
        return lines

    def read_lines() -> list[str]:
        lines = list(reads)
        head = []
        if man_items:
            head.append(f"「만」 없이 적은 숫자({', '.join(man_items)})는 만 원 단위로 읽었어요.")
        if mixed_items:
            head.append(f"매출은 원 단위로 적으셨지만, 「만」 없이 적은 비용({', '.join(mixed_items)})은 만 원으로 읽었어요. "
                        "원이 맞으면 「100원」처럼 알려 주세요.")
        lines = head + lines
        if hr["how"]:
            lines.append(f"일한 시간은 {hr['how']} = {dec_str(h)}시간으로 계산했어요.")
        if state["default_days"]:
            lines.append("쉬는 날을 몰라 주 6일로 봤어요. 다르면 「주5일」처럼 알려 주세요.")
        return lines

    if no_costs:
        # 비용을 하나도 말하지 않았으면 매출을 남는 돈처럼 보여 주지 않고 비용부터 묻는다
        out.append(f"**매출 {won(sales_won)}에서 뺄 비용을 아직 말하지 않으셨어요.**")
        if zero_hours:
            out.append("비용을 알려 주시면 실제로 남는 돈을 계산해 드려요. 일한 시간이 0시간이라 실제 시급은 계산하지 않아요.")
        else:
            out.append(("비용과 일한 시간을" if h is None else "비용을") + " 알려 주시면 실제로 남는 돈과 사장님 실제 시급을 계산해 드려요.")
        if thorough:
            out += [""] + ck_lines
        else:
            out += ["", "**이런 비용이 나가는지 알려 주세요.**", ", ".join(missing_items),
                    "있는 것만 금액과 함께 이어서 말해 주세요(예: 「재료비 300만」). 남는 돈만 알면 「월 150 남아요」처럼 말해도 돼요."]
        kl = kind_lines(False)
        if kl:
            out += [""] + kl
        rl = read_lines()
        if rl:
            out += [""] + rl
        return {
            "status": "need_costs", "mode": mode, "industry": industry,
            "data": {"sales": sales_won, "no_costs": True, "missing_items": missing_items, "hold": "", "hours": dec_str(h_ck) if h_ck is not None else None},
            "result_text": re.sub(r"\n{3,}", "\n\n", "\n".join(out)),
        }

    if mode == "normal":
        verdict = f", {grade(before_p)}" if show_verdict_cash else ""
        if share is not None:
            verb0 = "모자라요" if before < 0 else "남아요"
            out.append(f"**가게 전체로는 지난달 {basis} {won(abs(before))}이 {verb0}(매출의 {before_p}%{verdict}).**")
        elif before < 0:
            out.append(f"**{basis}으로도 지난달 {won(-before)}이 모자라요(매출의 {before_p}%{verdict}).**")
        else:
            out.append(f"**{basis}으로는 지난달 {won(before)}이 남아요(매출의 {before_p}%{verdict}).**")
    else:
        pshare = f"(매출의 {before_p}%)" if sales_won else ""
        whole = "가게 전체로 " if share is not None else ""
        if before < 0:
            out.append(f"**말씀하신 남는 돈으로 보면 {whole}지난달 {won(-before)}이 모자라요{pshare}.**")
        else:
            out.append(f"**말씀하신 남는 돈으로 보면 {whole}지난달 {won(before)}이 남아요{pshare}.**")
        more_rows = [(n, a) for n, a, _ in cash_rows if a != 0]
        if more_rows:
            listed = ", ".join(f"{n} {won(a)}" for n, a in more_rows)
            if net_won < 0:
                out.append(f"말씀하신 적자 {won(-net_won)}에 {listed}을 더한 금액이에요.")
            else:
                out.append(f"말씀하신 남는 돈 {won(net_won)}에서 {listed}을 뺀 금액이에요.")
    if share is not None:
        if my_before >= 0:
            out.append(f"사장님 몫({share_rd['desc']})은 {won(my_before)}이에요.")
        else:
            out.append(f"사장님 몫({share_rd['desc']})으로는 {won(-my_before)}이 모자라요.")
    if zero_hours and family_tv is None:
        out.append("사장님이 직접 일한 시간이 0시간이라 내 시간 값은 0원으로 봤어요.")
    elif time_value is not None and after is not None:
        how = f"({dec_str(h)}시간 × {won(rate_used)})" if (h is not None and rate_used is not None) else ""
        fam_txt = f" + 가족 시간 값 {won(family_tv)}({dec_str(fh)}시간 × {won(fam_rate)})" if family_tv is not None else ""
        verb = "남아요" if after >= 0 else "모자라요"
        if share is not None:
            out.append(f"내 시간 값 {won(time_value)}{how}{fam_txt}까지 치면 사장님 몫에서 {won(abs(after))}이 {verb}.")
        else:
            pshare = ""
            if after_p is not None:
                pshare = f"(매출의 {after_p}%, {grade(after_p)})" if show_verdict_after else f"(매출의 {after_p}%)"
            out.append(f"내 시간 값 {won(time_value)}{how}{fam_txt}까지 치면 {won(abs(after))}이 {verb}{pshare}.")
    elif hr.get("unclear"):
        out.append(
            "일한 시간에서 요일이나 쉬는 날을 다 읽지 못했어요. "
            "「화~토 10시간, 일요일 6시간, 월요일 휴무」처럼 요일과 하루 시간을 같이 이어서 말해 주세요."
        )
    else:
        out.append(
            "내 시간 값이 포함이 안 돼 있으면, 현금만 보고 남는 줄 알기 쉬워요. "
            "지난달에 장보기, 준비, 정산, 문의 답장까지 써서 일한 시간을 이어서 말해 주세요. 예: 주6일 10시간씩"
        )
    out.append("")
    if wage is not None:
        caveat = " 빠진 비용이 있어 실제로는 이보다 낮아요." if hold_reason else ""
        basis = (f"사장님 {dec_str(h)}시간 + 가족 {dec_str(fh)}시간 = {dec_str(H)}시간 기준" if family_tv is not None
                 else f"일한 {dec_str(h)}시간 기준")
        if share is not None:
            basis = f"사장님 몫 {won(my_before)}, {basis}"
        out.append(f"**사장님 실제 시급: {won(wage)}** ({basis}, 2026년 최저시급 {won(MIN_WAGE_2026)}의 {wage_ratio}%){caveat}")
        if wage_owner is not None:
            out.append(f"가족 시간을 빼고 사장님 시간만으로 나누면 {won(wage_owner)}이에요. 가족이 월급 없이 일한 몫이 들어 있는 금액이에요.")
        if wage > WAGE_HIGH_TIMES * MIN_WAGE_2026:
            out.append(f"시급이 최저시급의 {WAGE_HIGH_TIMES}배가 넘어요. 매출·비용·일한 시간 숫자에 0이 하나 더 붙거나 빠지지 않았는지 "
                       "확인해 주세요. 맞다면 이대로 보셔도 돼요.")
    elif h is not None:
        out.append(f"**사장님 실제 시급: 계산할 수 없어요.** {basis}으로 남은 돈이 없어요.")
    elif zero_hours:
        out.append("**사장님 실제 시급: 계산하지 않았어요.** 일한 시간이 0시간이라 시간으로 나눌 수 없어요.")
    elif time_value is not None:
        out.append("일한 시간을 알려 주시면 사장님 실제 시급도 계산해요.")
    if hours_note:
        out.append(hours_note)

    kl = kind_lines(True)
    if kl and not is_example:
        out += [""] + kl

    if thorough:
        if sales_won:
            extra_rows = []
            if share is not None and before > 0:
                extra_rows.append(("동업자 몫", before - my_before))
            if time_value is not None:
                extra_rows.append((TIME_VALUE, time_value))
            if family_tv is not None:
                extra_rows.append(("가족 시간 값", family_tv))
            if time_value is not None and not (zero_hours and family_tv is None):
                final_label = "내 시간 값까지 치고 사장님 몫에 남는 돈" if share is not None else "내 시간 값까지 치고 남는 돈"
                final_amount = after
            else:
                final_label = "사장님 몫" if share is not None else f"{basis} 남는 돈"
                final_amount = my_before
            out += [""] + bar_table(sales_won, rows_for_cash, extra_rows, final_label, final_amount)
        out += [""] + ck_lines

    # 빠진 비용 묻기: 체크리스트(normal)와, 현장 댓글이 많이 짚은 비용(목록은 위에서 만든다)
    if not is_example:
        out.append("")
        if hold_reason:
            out.append(f"**{hold_reason}**")
        if thorough:
            if costs_confirmed:
                out.append("말씀하신 비용이 전부라고 보고, 빈칸은 없는 것으로 계산했어요.")
        elif costs_confirmed:
            out.append("말씀하신 비용이 전부라고 보고 계산했어요.")
        elif missing_items:
            if mode == "normal" and before < 0:
                out.append("**빠진 비용이 있으면 실제로는 이보다 더 모자라요.**")
                out.append(f"혹시 이것도 나가요? {', '.join(missing_items)}")
            elif mode == "normal":
                out.append("**빠진 비용이 있으면 실제로는 이보다 덜 남아요.**")
                out.append(f"혹시 이것도 나가요? {', '.join(missing_items)}")
            else:
                out.append("**이 남는 돈에서 아래도 뺐나요? 안 뺐다면 실제로는 이보다 덜 남아요.**")
                out.append(f"혹시 이것도 빼야 하나요? {', '.join(missing_items)}")
            out.append("있으면 금액과 함께 이어서 말해 주세요(예: 「부가세 낼 몫 60만」). 없으면 「다 말했어요」라고 해 주세요.")
    if unknown:
        out += ["", f"금액을 모르는 항목({', '.join(unknown)})은 빼고 계산했어요. 금액을 알면 이어서 말해 주세요."]
    rl = read_lines()
    if rl:
        out += [""] + rl

    top_cash = sorted(cash_rows, key=lambda row: (-row[1], row[2]))[:2]
    if not detail and not thorough:
        if used_default_rate:
            out += ["", f"시간당 금액은 {MIN_WAGE_SOURCE}으로 쳤어요."]
        offer = "" if is_example else "\n" + THOROUGH_OFFER
        if mode == "normal":
            out += ["", "원인, 최저시급만큼 남기는 방법, 항목 표는 「자세히」라고 하면 보여 드려요." + offer]
        else:
            closing = []
            if mode == "net":
                closing.append("매출과 비용을 하나씩 알려 주시면 어디서 새는지도 계산해 드려요.")
            if h is not None:
                closing.append("최저시급만큼 남기는 방법은 「자세히」라고 하면 보여 드려요.")
            if closing:
                for line in closing[:-1]:
                    out += ["", line]
                out += ["", closing[-1] + offer]
            elif offer:
                out += ["", THOROUGH_OFFER]
    else:
        if mode == "normal" and top_cash:
            out += ["", "**원인**"]
            n0, a0, _ = top_cash[0]
            out.append(f"- 여기가 제일 크게 나가요: {n0} {won(a0)}({pct(a0, sales_won)}%)")
            if time_value is not None and time_value > 0:
                out.append(f"- 내 시간 값 {won(time_value)}({pct(time_value, sales_won)}%)이 비용에 안 잡혀 있었어요.")
            elif len(top_cash) > 1:
                n1, a1, _ = top_cash[1]
                out.append(f"- 그다음은 {n1} {won(a1)}({pct(a1, sales_won)}%)이에요.")

        if whatif:
            how_many = {2: "둘 중 하나", 3: "셋 중 하나"}.get(len(whatif), "하나")
            out += ["", f"**최저시급만큼 남기려면 ({how_many})**"]
            out += [f"{i + 1}. {line}" for i, line in enumerate(whatif)]
        elif wage is not None:
            out += ["", "이미 최저시급 이상 남고 있어요. 지금 구조를 유지하면서 큰 비용만 점검해 보세요."]

        if mode == "normal" and top_cash:
            out += ["", "**이번 달 점검**"]
            out += [f"- {n}: {check_for(n)}" for n, _, _ in top_cash]

        if table and not thorough:
            out += ["", "| 항목 | 금액(원) | 매출 대비 | 표시 |", "|---|---:|---:|---|"]
            for row in table:
                out.append(f"| {row['name']} | {row['amount']:,} | {row['share_pct']}% | {'큰 비중' if row['big'] else ''} |")

        guide: list[str] = []
        if mode == "implied":
            guide.append(f"{IMPLIED_COST}은 매출에서 말씀하신 남는 돈을 뺀 값이에요.")
        if used_default_rate:
            guide.append(f"시간당 금액은 {MIN_WAGE_SOURCE}을 기본값으로 썼어요.")
        if wage is not None or whatif:
            guide.append(f"실제 시급과 역산은 {MIN_WAGE_SOURCE}을 기준으로 했어요.")
        if share is not None:
            guide.append("동업이면 가게 전체 남는 돈에 사장님 몫을 곱해 실제 시급과 역산을 계산했어요.")
        if family_tv is not None:
            guide.append("가족 시간 값은 사장님과 같은 시간당 금액으로 쳤어요.")
        if amortized_sum:
            guide.append("한 번에 낸 돈은 쓸 기간으로 나눠 달마다 비용에 넣었어요(손익 기준).")
        vat_s = (vat or "").strip()
        if vat_s in ("포함", "별도"):
            guide.append(f"부가세는 매출에 {vat_s}으로 받았고, 세액은 따로 빼지 않았어요.")
        else:
            guide.append("부가세 포함 여부를 몰라 세액은 따로 빼지 않았어요.")
        guide.append("판정 기준(0%·15%)과 큰 비중(20%)은 어디남나 기본 기준이에요. 업계 기준이 아니에요.")
        guide += notes
        out += ["", "**가정 안내**"] + [f"- {g}" for g in guide]
        if thorough:
            out += ["", "간단히 보려면 「간단히」라고 해 주세요."]
        elif not is_example:
            out += ["", THOROUGH_OFFER]

    return {
        "status": "ok" if time_value is not None else "partial",
        "mode": mode,
        "industry": industry,
        "data": {
            "sales": sales_won,
            "net_profit": net_won,
            "cash_cost_sum": cash_sum,
            "before": before,
            "before_pct": str(before_p) if before_p is not None else None,
            "before_grade": grade(before_p) if before_p is not None else None,
            "my_share": str(share) if share is not None else None,
            "my_before": my_before,
            "time_value": time_value,
            "family_time_value": family_tv,
            "hours": dec_str(h_ck) if h_ck is not None else None,
            "total_hours": dec_str(H) if H is not None else None,
            "after": after,
            "after_pct": str(after_p) if after_p is not None else None,
            "after_grade": grade(after_p) if after_p is not None else None,
            "real_hourly_wage": wage,
            "owner_only_hourly_wage": wage_owner,
            "wage_vs_min_pct": str(wage_ratio) if wage_ratio is not None else None,
            "what_if": whatif,
            "unknown_items": unknown,
            "missing_items": missing_items,
            "one_time": [{"name": n, "total": t, "months": str(m) if m else None} for n, t, m in one_time_rows],
            "amortized_sum": amortized_sum,
            "loan_principal_sum": principal_sum,
            "bank": before + amortized_sum - principal_sum + deferred,
            "hold": hold_reason,
            "table": table,
        },
        "result_text": re.sub(r"\n{3,}", "\n\n", "\n".join(out)),
    }


# 가상 예시 3세트. 통계가 아니다. 숫자 정본: 빌더전준비/03_예시3세트.md
EXAMPLES: dict[str, dict] = {
    "카페": {
        "business_type": "동네 가게·카페·음식점",
        "sales": 12_000_000,
        "costs": [
            {"name": "식재료·원재료", "amount": 4_200_000},
            {"name": "직원·알바 인건비", "amount": 2_400_000},
            {"name": "임대료 나눔", "amount": 1_800_000},
            {"name": "공과금", "amount": 360_000},
            {"name": "카드·결제 수수료", "amount": 300_000},
            {"name": "포장·소모품", "amount": 240_000},
            {"name": "폐기", "amount": 360_000},
            {"name": "광고·홍보", "amount": 120_000},
        ],
        "hours": 260,
        "hourly_rate": None,
    },
    "온라인": {
        "business_type": "온라인 판매",
        "sales": 4_800_000,
        "costs": [
            {"name": "매입·제작 원가", "amount": 1_920_000},
            {"name": "플랫폼 수수료", "amount": 288_000},
            {"name": "포장·배송", "amount": 360_000},
            {"name": "광고비", "amount": 720_000},
            {"name": "반품·교환", "amount": 192_000},
        ],
        "hours": 80,
        "hourly_rate": 15_000,
    },
    "강의": {
        "business_type": "강의·서비스·프리랜서",
        "sales": 2_400_000,
        "costs": [
            {"name": "플랫폼·중개 수수료", "amount": 240_000},
            {"name": "장소 대여", "amount": 400_000},
            {"name": "자료·도구", "amount": 80_000},
            {"name": "이동비", "amount": 60_000},
            {"name": "광고·홍보", "amount": 200_000},
        ],
        "hours": 60,
        "hourly_rate": 20_000,
    },
}

EXAMPLE_INTRO = {
    "카페": "가상 예시예요(통계가 아니에요). 매출 1,200만 원 동네 카페, 사장님이 지난달 260시간(하루 10시간 × 26일) 일한 경우예요.",
    "온라인": "가상 예시예요(통계가 아니에요). 매출 480만 원 온라인 셀러, 지난달 80시간을 시간당 15,000원으로 친 경우예요.",
    "강의": "가상 예시예요(통계가 아니에요). 매출 240만 원 강의·서비스 판매자, 지난달 60시간을 시간당 20,000원으로 친 경우예요.",
}


def example(case, detail: bool = False) -> dict:
    key = "카페"
    for k in EXAMPLES:
        if case and k in case:
            key = k
    if case and any(w in case for w in ("쿠팡", "스마트스토어", "셀러", "쇼핑몰")):
        key = "온라인"
    if case and any(w in case for w in ("프리랜서", "서비스", "강사")):
        key = "강의"
    res = calculate(**EXAMPLES[key], detail=detail, is_example=True)
    res["result_text"] = EXAMPLE_INTRO[key] + "\n\n" + res["result_text"]
    res["example"] = key
    return res


# 정해진 안내 문장. 에이전트 지시문이 아니라 서버가 붙여, 같은 질문이면 같은 문장이 나온다(결정로그 22번).
NOTICE_TEXT = {
    "소개": "어디남나는 지난달 매출과 비용에 사장님 시간 값까지 넣어 실제로 남는 돈과 사장님 실제 시급을 계산해 드려요. "
            "지난달 매출과 비용, 또는 한 달에 남는 돈과 일한 시간을 알려 주시거나 「예시로 보여줘」라고 해 보세요.",
    "숫자 찾기": "지난달 매출은 카드 단말기나 배달앱 정산 내역에서, 재료비·월세·인건비는 통장 출금 내역에서 찾아보세요. "
               "대략 숫자로 시작해도 돼요.",
    "한 달 숫자 아님": "어디남나는 한 달 매출과 비용으로 계산해요. 지난달 매출과 비용, 또는 한 달에 남는 돈과 일한 시간을 알려 주세요.",
    "다른 기간": "지난달 숫자로 계산해요. 지난달 매출이나 남는 돈을 알려 주세요.",
    "계산 방법": "현금으로 남는 돈은 매출에서 비용을 뺀 돈이에요. 내 시간 값은 일한 시간에 시간당 금액"
               f"(따로 정하지 않으면 2026년 최저시급 {won(MIN_WAGE_2026)})을 곱한 값이고, "
               "사장님 실제 시급은 현금으로 남는 돈을 일한 시간으로 나눈 값이에요. "
               "최저시급은 사장님 시간을 남에게 맡길 때 드는 가장 적은 금액이라 기본값으로 써요. "
               "숫자를 어떻게 읽었는지는 결과 아래 줄에 적혀 있어요.",
    "세금": "세금 액수는 어디남나가 계산하지 않아요. 홈택스(국세청 126)나 세무사에게 확인해 보세요. "
          "낼 몫을 알면 「부가세 낼 몫 60만」처럼 말해 주시면 빼서 계산해요.",
    "4대보험": "4대보험·퇴직금은 급여명세서나 4대보험 고지서 금액을 보거나, 세무·노무 담당자에게 확인해 보세요. "
             "금액을 알면 이어서 말해 주세요.",
    "범위 밖": "업종 평균 같은 통계, 대출·투자 상담, 홍보 문구는 어디남나가 하지 않아요. "
             "사장님 지난달 숫자로 남는 돈과 실제 시급을 계산해 드려요.",
    "여러 달": "여러 달 추세는 어디남나가 보지 않아요. 가장 최근 달 숫자로 계산했어요. 평소 달처럼 다른 달로 보려면 그 달 숫자만 다시 말해 주세요.",
    "미리 받은 돈": "매출에 몇 달 치를 한꺼번에 받은 회원권·정액권·선납이 섞여 있으면 이번 달에 실제로 남는 돈보다 많아 보여요. "
               "이번 달 몫을 알려 주시면 그 몫으로 다시 계산해요.",
    "개인정보": "주민등록번호·전화번호·계좌번호는 적지 않아도 계산할 수 있어요.",
}
PRICE_HEAD = "가격을 올릴지, 계속할지는 손님과 상권까지 봐야 해서 어디남나가 정해 드리지 않아요."
PRICE_WHATIF = "위 「최저시급만큼 남기려면」에 무엇을 얼마나 바꿔야 하는지 나와요."
PRICE_MISSING = "결과에서 묻는 숫자를 알려 주시면 최저시급만큼 남기려면 무엇을 얼마나 바꿔야 하는지 계산해 드려요."
PRICE_NO_NUMBERS = "지난달 매출과 비용, 일한 시간을 알려 주시면 최저시급만큼 남기려면 가격을 몇 % 올려야 하는지 계산해 드려요."
# 결과 뒤에 붙이는 순서와, 숫자 없이 안내만 할 때의 순서. 「여러 달」은 계산한 뒤에만 붙인다
ASKED_ORDER = ("여러 달", "미리 받은 돈", "가격·폐업", "계산 방법", "세금", "4대보험", "범위 밖", "개인정보")
GUIDE_ORDER = ("소개", "숫자 찾기", "한 달 숫자 아님", "다른 기간", "가격·폐업", "계산 방법", "세금", "4대보험", "범위 밖", "개인정보")


def _topics(values, order) -> list[str]:
    got = {str(v).strip() for v in (values or [])}
    return [t for t in order if t in got]


def respond(asked=None, **kw) -> dict:
    """calculate 결과 뒤에 사장님이 같이 물은 것의 정해진 안내 문장을 붙인다.

    가격·폐업을 물으면 「최저시급만큼 남기려면」이 보이도록 자세한 결과로 계산하고,
    그 칸이 있는지에 따라 문장을 고른다. 모르는 주제는 붙이지 않는다.
    """
    topics = _topics(asked, ASKED_ORDER)
    if "가격·폐업" in topics:
        kw["detail"] = True
    res = calculate(**kw)
    if res.get("status") in ("need_input", "check_input"):
        topics = [t for t in topics if t != "여러 달"]  # 계산하지 못했으면 「가장 최근 달 숫자로 계산했어요」를 붙이지 않는다
    lines = []
    for t in topics:
        if t == "가격·폐업":
            data = res.get("data") or {}
            if data.get("what_if"):
                lines.append(f"{PRICE_HEAD} {PRICE_WHATIF}")
            elif data.get("real_hourly_wage") is not None:
                lines.append(PRICE_HEAD)
            else:
                lines.append(f"{PRICE_HEAD} {PRICE_MISSING}")
        else:
            lines.append(NOTICE_TEXT[t])
    if lines:
        res["result_text"] = res["result_text"].rstrip() + "\n\n" + "\n\n".join(lines)
    res["notices"] = topics
    return res


def guide(topics=None) -> dict:
    """숫자 없이 묻는 말에 정해진 안내 문장을 돌려준다. 주제가 없거나 모르는 주제뿐이면 소개를 돌려준다."""
    wanted = {str(v).strip() for v in (topics or [])}
    if "숫자 찾기" in wanted:
        wanted.add("소개")  # 얼마 버는지 모르겠다는 말에는 소개 뒤에 숫자 찾는 곳을 붙인다
    ts = _topics(wanted, GUIDE_ORDER) or ["소개"]
    lines = [f"{PRICE_HEAD} {PRICE_NO_NUMBERS}" if t == "가격·폐업" else NOTICE_TEXT[t] for t in ts]
    return {"status": "guide", "topics": ts, "result_text": "\n\n".join(lines)}
