"""어디남나 계산 MCP 서버 (Streamable HTTP).

Be My Agent Builder의 MCP Server(Git 소스 빌드)로 띄운다. 상태를 두지 않고(stateless),
같은 입력이면 같은 결과 글을 돌려준다. 계산은 calc.py가 한다.
"""

import os
from typing import Annotated

import uvicorn
from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer

import calc

server = MCPServer(
    name="eodinamna-calc",
    instructions=(
        "어디남나 계산 도구예요. 사장님이 적은 숫자를 바꾸지 말고 원문 그대로 넘기세요. "
        "도구가 돌려준 글을 고치지 말고 그대로 보여 주세요."
    ),
)


class Cost(BaseModel):
    name: Annotated[str, Field(description="비용 이름. 사장님이 쓴 말 그대로. 예: 식재료, 월세, 광고비")]
    amount: Annotated[
        str,
        Field(description="금액. 사장님이 쓴 표기 그대로. 예: 420, 420만, 4,200,000, 오백, 300~350, 매출의 40%, 주 90만, 0, 모름"),
    ]


@server.tool(
    name="calculate_profit",
    description=(
        "지난달 매출과 비용(또는 사장님이 말한 남는 돈)으로, 사장님 시간 값을 넣기 전과 후에 실제로 남는 돈과 사장님 실제 시급을 계산하고, 빠졌을 수 있는 비용을 물어요. "
        "detail이 true면 원인, 최저시급만큼 남기는 방법(역산), 이번 달 점검, 항목 표, 가정 안내까지 보여 줘요. "
        "매출, 남는 돈, 비용, 일한 시간 중 숫자가 하나라도 있으면 반드시 이 도구를 부르세요. 직접 계산하지 마세요. "
        "숫자는 사장님이 쓴 표기 그대로 넘기세요(800, 480만, 천오백, 4500~5000, 하루 40만, 매출의 40% 모두 됨). 만을 붙이거나 곱하지 마세요. "
        "돌려준 글을 한 글자도 고치지 말고 그대로 보여 주세요."
    ),
)
def calculate_profit(
    sales: Annotated[str, Field(description="지난달 매출. 사장님이 쓴 표기 그대로. 하루·한 주·1년 매출이면 기간 말까지 넣고(하루 40만, 주 250만, 1년 1억 5천), 평일·주말을 나눠 말하면 그대로(평일 100만 주말 150만). 모르면 빈칸.")] = "",
    costs: Annotated[list[Cost], Field(description="비용 목록. 사장님 시간 값은 넣지 말고 hours로 넘기세요.")] = [],
    business_type: Annotated[str, Field(description="업종. 예: 동네 카페, 스마트스토어, 공방, 강의. 모르면 빈칸.")] = "",
    hours: Annotated[str, Field(description="사장님이 지난달 일한 시간. 장보기·준비·정산 포함. 곱하지 말고 말 그대로 넘기세요. 예: 260시간, 하루 10시간 26일, 주6일 10시간씩, 매일 12시간, 9시부터 6시까지 25일, 평일 10시간 주말 13시간. 모르면 빈칸.")] = "",
    hourly_rate: Annotated[str, Field(description="사장님 시간당 금액. 사장님이 말한 경우만. 모르면 빈칸(2026년 최저시급을 씀).")] = "",
    time_value_total: Annotated[str, Field(description="사장님이 시간 값 합계 금액을 직접 말한 경우만. 아니면 빈칸.")] = "",
    vat: Annotated[str, Field(description="매출에 부가세가 포함인지: 포함, 별도, 모름")] = "모름",
    detail: Annotated[bool, Field(description="사장님이 「자세히」, 「표」, 「왜」, 「어떻게 하면」처럼 자세한 결과를 원하면 true. 기본 false.")] = False,
    costs_confirmed: Annotated[bool, Field(description="사장님이 「다 말했어요」, 「그게 다예요」, 「더 없어요」처럼 비용을 다 말했다고 하면 true. 기본 false.")] = False,
    net_profit: Annotated[str, Field(description="사장님이 「남아요」, 「순수익」, 「가져가요」처럼 남는 돈을 직접 말한 경우만. 표기 그대로. 예: 150, 월평균 150, 300-400만원. 이때 costs에는 남는 돈에서 아직 안 뺀 비용만 넣으세요.")] = "",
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
    description=(
        "사장님이 「예시로 보여줘」, 「예시」, 「샘플」처럼 예시를 달라고 하거나, 숫자 없이 무엇을 하는지 물으면 부르세요. "
        "가상 예시(카페, 온라인, 강의) 하나를 계산해 돌려줘요. 기본은 카페예요. "
        "돌려준 글을 한 글자도 고치지 말고 그대로 보여 주세요."
    ),
)
def show_example(
    case: Annotated[str, Field(description="카페, 온라인, 강의 중 하나. 모르면 카페.")] = "카페",
    detail: Annotated[bool, Field(description="예시를 본 뒤 「자세히」라고 하면 true. 기본 false.")] = False,
) -> str:
    return calc.example(case, detail)["result_text"]


app = server.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
