"""어디남나 계산 MCP 서버 (Streamable HTTP).

Be My Agent Builder의 MCP Server(Git 소스 빌드)로 띄운다. 상태를 두지 않고(stateless),
같은 입력이면 같은 결과 글을 돌려준다. 계산은 calc.py가 한다.
도구 설명과 입력 스키마에는 기능과 쓰는 때만 적는다(빌더 안전성 검사 기준, 2026-12-06).
도구를 언제 부르고 결과를 어떻게 보여 줄지는 에이전트 지시문에서 정한다.
"""

import os
from typing import Annotated

import uvicorn
from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

import calc

server = MCPServer(
    name="eodinamna-calc",
    instructions=(
        "어디남나 계산 도구예요. 지난달 매출, 비용, 일한 시간으로 사장님 시간 값을 넣기 전과 후에 "
        "실제로 남는 돈과 사장님 실제 시급을 계산해 결과 글을 돌려줘요."
    ),
)

# 두 도구 모두 계산만 하고 아무것도 바꾸지 않으며, 같은 입력이면 같은 결과이고, 외부에 접속하지 않는다.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


class Cost(BaseModel):
    name: Annotated[str, Field(description="비용 이름. 사장님이 쓴 말 그대로의 글자. 예: 식재료, 월세, 광고비")]
    amount: Annotated[
        str,
        Field(description="금액. 사장님이 쓴 표기 그대로의 글자. 예: 420, 420만, 4,200,000, 오백, 300~350, 매출의 40%, 주 90만, 0, 모름"),
    ]


@server.tool(
    name="calculate_profit",
    title="손익과 실제 시급 계산",
    description=(
        "지난달 매출과 비용(또는 사장님이 말한 한 달 남는 돈)과 일한 시간으로, 사장님 시간 값을 넣기 전과 후에 "
        "실제로 남는 돈과 사장님 실제 시급을 계산하고, 빠졌을 수 있는 비용을 묻는 결과 글을 돌려줘요. "
        "detail이 true면 원인, 최저시급만큼 남기는 방법(역산), 이번 달 점검, 항목 표, 가정 안내까지 담아요. "
        "사장님이 매출, 남는 돈, 비용, 일한 시간 중 숫자를 말했을 때 쓰는 도구예요. "
        "800, 480만, 천오백, 4500~5000, 하루 40만, 매출의 40% 같은 표기를 그대로 읽어요."
    ),
    annotations=READ_ONLY,
)
def calculate_profit(
    sales: Annotated[str, Field(description="지난달 매출. 사장님이 쓴 표기 그대로의 글자. 하루·한 주·1년 매출은 기간 말을 포함하고(하루 40만, 주 250만, 1년 1억 5천), 평일·주말을 나눈 매출은 나눈 그대로(평일 100만 주말 150만). 모르면 빈 글자.")] = "",
    costs: Annotated[list[Cost], Field(description="비용 목록. 사장님 시간 값은 비용이 아니라 hours로 계산해요.")] = [],
    business_type: Annotated[str, Field(description="업종. 예: 동네 카페, 스마트스토어, 공방, 강의. 모르면 빈 글자.")] = "",
    hours: Annotated[str, Field(description="사장님이 지난달 일한 시간(장보기·준비·정산 포함). 사장님이 쓴 표기 그대로의 글자. 예: 260시간, 하루 10시간 26일, 주6일 10시간씩, 매일 12시간, 9시부터 6시까지 25일, 평일 10시간 주말 13시간. 모르면 빈 글자.")] = "",
    hourly_rate: Annotated[str, Field(description="사장님이 정한 시간당 금액. 말하지 않았으면 빈 글자이고, 그때는 2026년 최저시급으로 계산해요.")] = "",
    time_value_total: Annotated[str, Field(description="사장님이 직접 말한 시간 값 합계 금액. 없으면 빈 글자.")] = "",
    vat: Annotated[str, Field(description="매출의 부가세 포함 여부: 포함, 별도, 모름")] = "모름",
    detail: Annotated[bool, Field(description="자세한 결과(원인, 역산, 점검, 항목 표, 가정 안내)를 함께 담을지 여부. 사장님이 「자세히」, 「표」, 「왜」, 「어떻게 하면」처럼 요청한 경우 true. 기본 false.")] = False,
    costs_confirmed: Annotated[bool, Field(description="사장님이 「다 말했어요」, 「그게 다예요」, 「더 없어요」처럼 비용을 다 말했다고 한 경우 true이고, 이때는 빠진 비용 질문을 생략해요. 기본 false.")] = False,
    net_profit: Annotated[str, Field(description="사장님이 「남아요」, 「순수익」, 「가져가요」처럼 직접 말한 한 달 남는 돈. 표기 그대로의 글자. 예: 150, 월평균 150, 300-400만원. 이때 costs는 그 남는 돈에서 아직 빠지지 않은 비용이에요. 없으면 빈 글자.")] = "",
) -> str:
    res = calc.calculate(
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
    )
    return res["result_text"]


@server.tool(
    name="show_example",
    title="가상 예시 계산",
    description=(
        "가상 예시(카페, 온라인, 강의) 하나를 계산해 결과 글을 돌려줘요. 통계가 아닌 가상 숫자이고, 기본은 카페예요. "
        "사장님이 「예시로 보여줘」, 「예시」, 「샘플」처럼 예시를 원하거나, 숫자 없이 무엇을 하는지 물을 때 쓰는 도구예요."
    ),
    annotations=READ_ONLY,
)
def show_example(
    case: Annotated[str, Field(description="예시 종류: 카페, 온라인, 강의 중 하나. 모르면 카페.")] = "카페",
    detail: Annotated[bool, Field(description="예시의 자세한 결과를 함께 담을지 여부. 예시를 본 뒤 「자세히」라고 한 경우 true. 기본 false.")] = False,
) -> str:
    return calc.example(case, detail)["result_text"]


app = server.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
