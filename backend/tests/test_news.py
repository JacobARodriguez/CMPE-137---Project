"""News tone, relevance, de-duplication and grouping; Form 4 parsing; the
News & Filings routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.pipeline.news import build_articles, relevance, sentiment
from app.services import http as http_module
from app.services.base import FilingEvent, NewsItem
from app.services.http import install_test_transport, reset_http_clients
from app.services.real import FinnhubFundamentals, SecEdgarFilings, parse_form4_details

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fast_http(monkeypatch):
    monkeypatch.setattr(http_module, "RETRY_BASE_SECONDS", 0.0)
    reset_http_clients()
    yield
    reset_http_clients()


def item(headline, *, hours=1, url=None, body="", source="Reuters", ticker="NVDA"):
    return NewsItem(ticker, headline, body, NOW - timedelta(hours=hours), url, source)


# --- tone and relevance -------------------------------------------------------


@pytest.mark.parametrize(
    "headline,expected",
    [
        ("Nvidia beats estimates", "positive"),
        ("Nvidia faces probe over exports", "negative"),
        ("Nvidia to hold investor day", "neutral"),
        ("Nvidia surges despite lawsuit", "uncertain"),  # mixed cues: not forced
    ],
)
def test_sentiment(headline, expected):
    assert sentiment(headline) == expected


def test_relevance_levels():
    assert (
        relevance(item("Nvidia unveils chip"), "NVDA", "NVIDIA Corporation") == "high"
    )
    assert (
        relevance(
            item("Chip stocks rally", body="Nvidia led gains."),
            "NVDA",
            "NVIDIA Corporation",
        )
        == "medium"
    )
    assert relevance(item("Oil prices rise"), "NVDA", "NVIDIA Corporation") == "low"


# --- de-duplication and grouping ----------------------------------------------


def test_same_url_or_headline_is_one_article_with_every_ticker():
    rows = [
        (
            item("Nvidia and AMD rally", url="https://x/1"),
            "alpaca",
            "NVDA",
            "NVIDIA Corp",
        ),
        (
            item("Nvidia and AMD rally", url="https://x/1", ticker="AMD"),
            "alpaca",
            "AMD",
            "Advanced Micro Devices",
        ),
        (
            item("NVIDIA  and AMD rally", url=None, hours=2),
            "finnhub",
            "NVDA",
            "NVIDIA Corp",
        ),
    ]
    articles = build_articles(rows)
    assert len(articles) == 1
    assert articles[0].tickers == ("NVDA", "AMD")


def test_coverage_of_one_event_is_grouped_not_double_counted():
    rows = [
        (
            item(
                "Nvidia unveils Blackwell Ultra chip at keynote",
                hours=1,
                source="Reuters",
            ),
            "finnhub",
            "NVDA",
            "NVIDIA Corp",
        ),
        (
            item(
                "Nvidia unveils Blackwell Ultra chip during keynote event",
                hours=3,
                source="CNBC",
            ),
            "finnhub",
            "NVDA",
            "NVIDIA Corp",
        ),
        (
            item("Nvidia shares slip on export worries", hours=2),
            "alpaca",
            "NVDA",
            "NVIDIA Corp",
        ),
    ]
    articles = build_articles(rows)
    assert len(articles) == 2
    grouped = next(a for a in articles if a.similar_count)
    assert grouped.source == "Reuters"  # newest stands for the group
    assert grouped.similar_sources == ("CNBC",)


def test_similar_stories_days_apart_are_separate_events():
    rows = [
        (
            item("Nvidia unveils Blackwell Ultra chip at keynote", hours=1),
            "f",
            "NVDA",
            "NVIDIA Corp",
        ),
        (
            item("Nvidia unveils Blackwell Ultra chip at keynote again", hours=80),
            "f",
            "NVDA",
            "NVIDIA Corp",
        ),
    ]
    assert all(a.similar_count == 0 for a in build_articles(rows))


def test_unrelated_articles_are_dropped_and_summaries_are_truncated_not_written():
    long_body = "Nvidia " + "word " * 200
    rows = [
        (item("Nvidia earnings preview", body=long_body), "f", "NVDA", "NVIDIA Corp"),
        (item("Best dividend funds for 2027"), "f", "NVDA", "NVIDIA Corp"),
    ]
    articles = build_articles(rows)
    assert [a.headline for a in articles] == ["Nvidia earnings preview"]
    assert articles[0].summary.endswith("...")
    assert len(articles[0].summary) <= 280
    assert articles[0].summary.startswith("Nvidia word")  # provider text, verbatim
    assert build_articles(rows)[0].id == articles[0].id  # stable


def test_market_news_has_no_company_and_market_relevance():
    a = build_articles(
        [(item("Stocks slip ahead of CPI", ticker=""), "finnhub", "", "")]
    )
    assert a[0].relevance == "market" and a[0].tickers == ()


# --- Form 4 -------------------------------------------------------------------


def test_form4_sale_is_described_not_called_bearish():
    d = parse_form4_details((FIXTURES / "sec_form4_sale.xml").read_text())
    assert d.owner == "Seller Sam; Trust Theresa"
    assert [t.kind for t in d.trades] == ["open_market_sale", "open_market_sale"]
    assert "sold 151 shares on the open market (about $47,497)" in d.summary
    assert "not necessarily a negative signal" in d.summary
    assert "bearish" not in d.summary.lower()


def test_form4_exercise_and_tax_withholding_are_not_market_trades():
    # The "award" fixture is an option exercise (M) plus shares withheld for
    # taxes (F), with a footnote in place of a price.
    d = parse_form4_details((FIXTURES / "sec_form4_award.xml").read_text())
    assert {t.kind for t in d.trades} == {"exercise", "tax_withholding"}
    assert "withheld to pay taxes" in d.summary
    assert "open market" not in d.summary


def test_form4_codes_roles_and_derivatives():
    xml = """<ownershipDocument>
      <reportingOwner>
        <reportingOwnerId><rptOwnerName>Jane Doe</rptOwnerName></reportingOwnerId>
        <reportingOwnerRelationship>
          <isDirector>0</isDirector><isOfficer>1</isOfficer>
          <officerTitle>evp, Chief Financial Officer</officerTitle>
        </reportingOwnerRelationship>
      </reportingOwner>
      <nonDerivativeTable>
        <nonDerivativeTransaction>
          <transactionCoding><transactionCode>F</transactionCode></transactionCoding>
          <transactionAmounts>
            <transactionShares><value>300</value></transactionShares>
            <transactionPricePerShare><value>100</value></transactionPricePerShare>
            <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
          </transactionAmounts>
        </nonDerivativeTransaction>
        <nonDerivativeTransaction>
          <transactionCoding><transactionCode>G</transactionCode></transactionCoding>
          <transactionAmounts>
            <transactionShares><value>50</value></transactionShares>
            <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
          </transactionAmounts>
        </nonDerivativeTransaction>
      </nonDerivativeTable>
      <derivativeTable>
        <derivativeTransaction>
          <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
          <transactionAmounts>
            <transactionShares><value>1000</value></transactionShares>
          </transactionAmounts>
        </derivativeTransaction>
      </derivativeTable>
    </ownershipDocument>"""
    d = parse_form4_details(xml)
    assert d.role == "Evp, Chief Financial Officer"
    kinds = [(t.kind, t.derivative) for t in d.trades]
    assert kinds == [("tax_withholding", False), ("gift", False), ("exercise", True)]
    assert "withheld to pay taxes" in d.summary
    assert "gave 50 shares as a gift" in d.summary
    assert "open market" not in d.summary


async def test_form4_details_read_the_raw_xml_not_the_renderer():
    calls = []

    def respond(request):
        calls.append(request.url.path)
        return httpx.Response(200, text=(FIXTURES / "sec_form4_sale.xml").read_text())

    install_test_transport("sec_edgar", respond)
    client = SecEdgarFilings("Confluence/test (dev@example.invalid)")
    filing = FilingEvent(
        "AAPL",
        "4",
        (),
        "Form 4",
        NOW,
        "0000000000-26-000003",
        "https://www.sec.gov/Archives/edgar/data/320193/000000000026000003/xslF345X06/form4.xml",
    )
    d = await client.get_form4_details(filing)
    assert d is not None
    assert calls == ["/Archives/edgar/data/320193/000000000026000003/form4.xml"]
    not_form4 = FilingEvent("AAPL", "8-K", (), "8-K", NOW, "x", "https://www.sec.gov/x")
    assert await client.get_form4_details(not_form4) is None


async def test_form4_details_unavailable_returns_none():
    install_test_transport("sec_edgar", lambda r: httpx.Response(404))
    client = SecEdgarFilings("Confluence/test (dev@example.invalid)")
    filing = FilingEvent(
        "AAPL", "4", (), "Form 4", NOW, "a", "https://www.sec.gov/a/b.xml"
    )
    assert await client.get_form4_details(filing) is None


# --- market news provider -------------------------------------------------------


async def test_finnhub_market_news_parses_publisher():
    now = int(datetime.now(timezone.utc).timestamp())
    rows = [
        {
            "datetime": now - 60,
            "headline": "Stocks slip",
            "summary": "s",
            "url": "https://n/1",
            "source": "CNBC",
        },
        {"datetime": "bad", "headline": "Broken"},
        {"datetime": now, "headline": ""},
    ]
    install_test_transport("finnhub", lambda r: httpx.Response(200, json=rows))
    client = FinnhubFundamentals("t")
    news = await client.get_market_news(10)
    assert [(n.headline, n.source) for n in news] == [("Stocks slip", "CNBC")]
    install_test_transport("finnhub", lambda r: httpx.Response(200, json={"error": 1}))
    reset_http_clients()
    install_test_transport("finnhub", lambda r: httpx.Response(200, json={"error": 1}))
    assert await FinnhubFundamentals("t").get_market_news(10) == []


# --- routes -------------------------------------------------------------------


async def register(client):
    r = await client.post(
        "/auth/register", json={"email": "n@example.com", "password": "password123"}
    )
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_news_routes(api):
    client, _, _ = api
    assert (await client.get("/news")).status_code == 401
    headers = await register(client)
    await client.post("/watchlist", headers=headers, json={"ticker": "AAPL"})

    feed = (await client.get("/news", headers=headers)).json()
    assert feed["scope"] == "watchlist"
    assert feed["articles"], "mock company news should appear"
    assert all("AAPL" in a["tickers"] for a in feed["articles"])
    assert all(a["relevance"] in ("high", "medium") for a in feed["articles"])

    market = (await client.get("/news?scope=market", headers=headers)).json()
    assert market["articles"] and all(
        a["relevance"] == "market" for a in market["articles"]
    )
    assert "Mock wire" in market["sources"]

    neutral = (await client.get("/news?sentiment=positive", headers=headers)).json()
    assert all(a["sentiment"] == "positive" for a in neutral["articles"])
    assert (
        await client.get("/news?sentiment=great", headers=headers)
    ).status_code == 422
    assert (await client.get("/news?ticker=A$B", headers=headers)).status_code == 422
    assert (await client.get("/news?scope=all", headers=headers)).status_code == 422


async def test_filings_route(api):
    client, _, _ = api
    assert (await client.get("/filings")).status_code == 401
    headers = await register(client)
    empty = (await client.get("/filings", headers=headers)).json()
    assert empty["filings"] == []
    await client.post("/watchlist", headers=headers, json={"ticker": "MSFT"})
    body = (await client.get("/filings?days=365", headers=headers)).json()
    forms = {f["form"] for f in body["filings"]}
    assert forms == {"10-Q", "10-K"}
    assert all(f["description"] and f["insider"] is None for f in body["filings"])
    one = (await client.get("/filings?days=365&ticker=AAPL", headers=headers)).json()
    assert {f["ticker"] for f in one["filings"]} == {"AAPL"}
