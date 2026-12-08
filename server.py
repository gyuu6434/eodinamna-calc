"""어디남나 계산 MCP 서버 (Streamable HTTP).

Be My Agent Builder의 MCP Server(Git 소스 빌드)로 띄운다. 상태를 두지 않고(stateless),
같은 입력이면 같은 결과 글을 돌려준다. 계산은 calc.py가 한다.
도구 설명과 입력 스키마에는 기능과 쓰는 때만 적는다(빌더 안전성 검사 기준, 2026-12-06).
도구를 언제 부르고 결과를 어떻게 보여 줄지는 에이전트 지시문에서 정한다.
"""

import os
from typing import Annotated, Literal

import uvicorn
from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

import calc

server = MCPServer(
    name="eodinamna-calc",
    instructions=(
        "어디남나 계산 도구예요. 지난달 매출, 비용, 일한 시간으로 사장님 시간 값을 넣기 전과 후에 "
        "실제로 남는 돈과 사장님 실제 시급을 계산해 결과 글을 돌려줘요. 숫자 없이 묻는 말에는 정해진 안내 문장을 돌려줘요."
    ),
)

# 세 도구 모두 글만 만들고 아무것도 바꾸지 않으며, 같은 입력이면 같은 결과이고, 외부에 접속하지 않는다.
ASKED = Literal["세금", "4대보험", "가격·폐업", "계산 방법", "범위 밖", "여러 달", "미리 받은 돈", "개인정보"]
GUIDE_TOPIC = Literal["소개", "숫자 찾기", "한 달 숫자 아님", "다른 기간", "계산 방법", "세금", "4대보험", "가격·폐업", "범위 밖", "개인정보"]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


class Cost(BaseModel):
    name: Annotated[str, Field(description="비용 이름. 사장님이 쓴 말 그대로의 글자. 예: 식재료, 월세, 광고비")]
    amount: Annotated[
        str,
        Field(description="금액. 사장님이 쓴 표기 그대로의 글자. 예: 420, 420만, 4,200,000, 오백, 300~350, 매출의 40%, 주 90만, 1년 120, 분기 1200, 반기 150, "
                          "재료 300 + 200, 130 빼기 40(지원금을 뺀 비용), 건당 3300원 880건, 시급 11000 하루 9시간 주7일, 1인당 250 3명, "
                          "배달앱 매출 600의 15%(일부 매출에 붙는 비율), 0, 모름, 이미 빠짐, 100 이미 빠짐(매출로 말한 입금액이나 말한 남는 돈에서 이미 빠진 비용)"),
    ]
    kind: Annotated[
        Literal["monthly", "one_time", "loan_principal", "deposit", "owner_pay"],
        Field(description=(
            "돈의 성격. monthly는 달마다 나가는 비용(기본값이고 대출이자와 직원 월급도 여기에 해당), "
            "one_time은 한 번에 낸 큰돈(인테리어, 장비, 권리금)으로 years 기간에 맞춰 달마다 나눠 계산, "
            "loan_principal은 대출 원금 상환으로 손익 비용에서 빠지고 통장 기준에만 들어감, "
            "deposit은 보증금처럼 돌려받는 돈, owner_pay는 사장님이 가져가는 월급으로 둘 다 비용에서 빠짐. "
            "몇 달 치 재료·재고를 한 번에 산 돈은 one_time과 years(예: 6개월)로 나누면 재료비로 봄."
        )),
    ] = "monthly"
    years: Annotated[str, Field(description="one_time 돈을 쓸 기간. 사장님이 쓴 표기 그대로의 글자. 예: 5년, 3년 반, 1년 6개월, 60개월, 6개월. 모르면 빈 글자.")] = ""


@server.tool(
    name="calculate_profit",
    title="손익과 실제 시급 계산",
    description=(
        "지난달 매출과 비용(또는 사장님이 말한 한 달 남는 돈)과 일한 시간으로, 사장님 시간 값을 넣기 전과 후에 "
        "실제로 남는 돈과 사장님 실제 시급을 계산하고, 빠졌을 수 있는 비용을 묻는 결과 글을 돌려줘요. "
        "detail이 true면 원인, 최저시급만큼 남기는 방법(역산), 이번 달 점검, 항목 표, 가정 안내까지 담아요. "
        "thorough가 true면 순이익 항목 전체 점검표, 손익 기준과 통장 기준, 매출이 어디로 가는지 보여 주는 막대 표까지 담아요. "
        "동업 몫(my_share)과 가족이 월급 없이 일한 시간(family_hours)도 계산에 넣어요. "
        "사장님이 세금, 가격·폐업, 계산 방법처럼 같이 물은 것(asked)이 있으면 결과 글 뒤에 정해진 안내 문장을 붙여요. "
        "사장님 원문(message)이 있으면 칸 값과 대조해, 원문에 근거가 분명한 빠진 동업 몫·기간 말·이미 빠짐 표시를 바로잡고 결과 글에 밝혀요. "
        "사장님이 매출, 남는 돈, 비용, 일한 시간 중 숫자를 말했을 때 쓰는 도구예요. "
        "800, 480만, 천오백, 4500~5000, 하루 40만, 매출의 40%, 카드 900 + 현금 300, 적자 200, 건당 3300원 880건, "
        "시급 11000 하루 9시간 주7일, 월~토 10시간, 화요일 휴무 같은 표기를 그대로 읽어요."
    ),
    annotations=READ_ONLY,
)
def calculate_profit(
    sales: Annotated[str, Field(description="지난달 매출. 사장님이 쓴 표기 그대로의 글자. 하루·한 주·분기·1년 매출은 기간 말을 포함하고(하루 40만, 매일 40만, 주 250만, 분기 3600, 1년 1억 5천), 평일·주말을 나눈 매출은 나눈 그대로(평일 100만 주말 150만, 주말에만 하루 50만). 미리 받은 돈 중 다음 달 이후 몫을 뺀 매출은 780 빼기 200. 모르면 빈 글자.")] = "",
    costs: Annotated[list[Cost], Field(description="비용 목록. 사장님 시간 값은 비용이 아니라 hours로 계산해요.")] = [],
    business_type: Annotated[str, Field(description="업종. 예: 동네 카페, 스마트스토어, 공방, 강의. 모르면 빈 글자.")] = "",
    hours: Annotated[str, Field(description="사장님이 지난달 일한 시간(장보기·준비·정산 포함). 사장님이 쓴 표기 그대로의 글자. 예: 260시간, 하루 10시간 26일, 주6일 10시간씩, 매일 12시간, 9시부터 6시까지 25일, 평일 10시간 주말 13시간, 월~토 10시간, 화~토 10시간 일요일 6시간 월요일 휴무, 점심 1시간 빼고, 주3회 한번에 2시간, 분기 480시간, 카페 250 + 빵집 125(가게 여러 곳), 0시간. 모르면 빈 글자.")] = "",
    hourly_rate: Annotated[str, Field(description="사장님이 정한 시간당 금액. 말하지 않았으면 빈 글자이고, 그때는 2026년 최저시급으로 계산해요.")] = "",
    time_value_total: Annotated[str, Field(description="사장님이 직접 말한 시간 값 합계 금액. 없으면 빈 글자.")] = "",
    vat: Annotated[str, Field(description="매출의 부가세 포함 여부: 포함, 별도, 모름")] = "모름",
    detail: Annotated[bool, Field(description="자세한 결과(원인, 역산, 점검, 항목 표, 가정 안내)를 함께 담을지 여부. 사장님이 「자세히」, 「표」, 「왜 이렇게 적게 남아요」, 「어떻게 하면 더 남아요」처럼 요청한 경우 true. 기본 false.")] = False,
    costs_confirmed: Annotated[bool, Field(description="사장님이 「다 말했어요」, 「그게 다예요」, 「더 없어요」처럼 비용을 다 말했다고 한 경우 true이고, 이때는 빠진 비용 질문을 생략해요. 기본 false.")] = False,
    net_profit: Annotated[str, Field(description="사장님이 「남아요」, 「순수익」, 「가져가요」처럼 직접 말한 한 달 남는 돈. 표기 그대로의 글자. 예: 150, 월평균 150, 300-400만원, 적자 200, 마이너스 200, 마진 30%. 이때 costs는 그 남는 돈에서 더 뺄 비용이고, 남는 돈에서 이미 뺀 비용은 amount가 「이미 빠짐」이에요. 없으면 빈 글자.")] = "",
    my_share: Annotated[str, Field(description="동업일 때 사장님 몫. 표기 그대로의 글자. 예: 5:5, 6대4, 40%, 절반. 동업이 아니면 빈 글자이고, 사장님이 동업이 아니라고 했으면 없음.")] = "",
    family_hours: Annotated[str, Field(description="가족이 월급 없이 같이 일한 시간. 표기 그대로의 글자. 예: 와이프 하루 11시간 26일, 주6일 8시간씩. 사장님 시간은 hours에 따로 있어요. 없으면 빈 글자이고, 사장님이 없다고 했으면 없음.")] = "",
    thorough: Annotated[bool, Field(description="꼼꼼 점검 결과(순이익 항목 점검표, 손익·통장 기준, 막대 표, 원인과 역산)를 담을지 여부. 사장님이 「꼼꼼히」, 「항목별로 다」처럼 요청한 경우 true. 기본 false.")] = False,
    asked: Annotated[list[ASKED], Field(description=(
        "사장님이 숫자와 함께 물은 것과 결과에 덧붙일 안내. 세금(세금 액수), 4대보험(4대보험·퇴직금을 얼마로 잡을지), "
        "가격·폐업(가격을 올려도 되는지, 계속할지 접을지), 계산 방법(내 시간 값이 뭔지, 숫자가 어떻게 나왔는지, 왜 최저시급인지), "
        "범위 밖(업종 평균 같은 통계, 대출·투자 상담, 홍보 문구), 여러 달(여러 달 숫자를 한꺼번에 말함), "
        "미리 받은 돈(매출에 몇 달 치 회원권·정액권·선납이 섞였는데 이번 달 몫을 말하지 않음), "
        "개인정보(주민등록번호·전화번호·계좌번호가 섞임). 고른 것마다 결과 글 뒤에 정해진 안내 문장이 붙고, "
        "가격·폐업이면 최저시급만큼 남기는 방법이 보이는 자세한 결과로 계산해요. 없으면 빈 목록."
    ))] = [],
    message: Annotated[str, Field(description=(
        "사장님이 이번에 보낸 말 원문 그대로의 글자. 칸 값과 대조해 빠진 동업 몫, 금액·건수 앞의 기간 말(하루·주), "
        "이미 빠졌다는 말이 있는지 확인하는 데만 쓰고, 결과 글에는 근거가 된 짧은 조각만 인용하며 저장하지 않아요. 없으면 빈 글자."
    ))] = "",
) -> str:
    res = calc.respond(
        asked=asked,
        business_type=business_type or None,
        sales=sales or None,
        costs=[c.model_dump() for c in costs],
        hours=hours or None,
        hourly_rate=hourly_rate or None,
        time_value_total=time_value_total or None,
        vat=vat,
        detail=detail,
        costs_confirmed=costs_confirmed,
        net_profit=net_profit or None,
        my_share=my_share or None,
        family_hours=family_hours or None,
        thorough=thorough,
        message=message or None,
    )
    return res["result_text"]


@server.tool(
    name="show_example",
    title="가상 예시 계산",
    description=(
        "가상 예시(카페, 온라인, 강의) 하나를 계산해 결과 글을 돌려줘요. 통계가 아닌 가상 숫자이고, 기본은 카페예요. "
        "사장님이 「예시로 보여줘」, 「예시」, 「샘플」처럼 예시를 원할 때 쓰는 도구예요."
    ),
    annotations=READ_ONLY,
)
def show_example(
    case: Annotated[str, Field(description="예시 종류: 카페, 온라인, 강의 중 하나. 모르면 카페.")] = "카페",
    detail: Annotated[bool, Field(description="예시의 자세한 결과를 함께 담을지 여부. 예시를 본 뒤 「자세히」라고 한 경우 true. 기본 false.")] = False,
) -> str:
    return calc.example(case, detail)["result_text"]


@server.tool(
    name="show_guide",
    title="어디남나 안내 문장",
    description=(
        "계산할 숫자 없이 묻는 말에 맞는 어디남나의 정해진 안내 문장을 돌려줘요. "
        "인사나 무엇을 하는지 묻는 말, 얼마 버는지 모르겠다는 말, 한 개 가격처럼 한 달 숫자가 아닌 말, "
        "지난달이 아닌 기간 숫자만 있는 말, 계산 방법, 세금, 4대보험·퇴직금, 가격·폐업, 어디남나가 하지 않는 일, "
        "개인정보가 섞인 말에 쓰는 도구예요."
    ),
    annotations=READ_ONLY,
)
def show_guide(
    topics: Annotated[list[GUIDE_TOPIC], Field(description=(
        "안내할 것. 소개(인사, 무엇을 하는지), 숫자 찾기(얼마 버는지 모름, 소개 뒤에 숫자 찾는 곳이 붙음), "
        "한 달 숫자 아님(한 개·한 판 가격), 다른 기간(작년·성수기·방학처럼 지난달이 아닌 숫자만 있음), "
        "계산 방법(내 시간 값이 뭔지, 숫자가 어떻게 나왔는지, 왜 최저시급인지), 세금, 4대보험(4대보험·퇴직금을 얼마로 잡을지), "
        "가격·폐업(가격을 올려도 되는지, 계속할지 접을지), 범위 밖(업종 평균 같은 통계, 대출·투자 상담, 홍보 문구), "
        "개인정보(주민등록번호·전화번호·계좌번호가 섞임). 여러 개면 정해진 순서로 이어 붙여요."
    ))] = ["소개"],
) -> str:
    return calc.guide(topics)["result_text"]


app =server.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
