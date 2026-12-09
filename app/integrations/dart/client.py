"""OpenDART client: the company code list (corpCode.xml) and one company's key accounts (fnlttSinglAcnt.json).

DART answers errors with HTTP 200 and a status in the body: 000 is ok, 013 is "no data", 020 is the daily limit
(20,000 calls per key). The key travels in the query string, so an httpx error (whose text includes the URL) is
never logged or re-raised as is: DartError carries only its type name.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

import httpx

BASE_URL = "https://opendart.fss.or.kr/api"
ANNUAL_REPORT = "11011"  # 사업보고서; 11013 1분기, 11012 반기, 11014 3분기
NO_DATA = "013"


class DartError(RuntimeError):
    def __init__(self, status: str, message: str):
        super().__init__(f"DART error {status}: {message}")
        self.status = status


@dataclass(frozen=True)
class Corp:
    stock_code: str
    corp_code: str
    name: str


class DartClient:
    def __init__(self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self._key = api_key
        self._http = httpx.AsyncClient(base_url=BASE_URL, timeout=httpx.Timeout(10.0, read=30.0), transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict) -> httpx.Response:
        try:
            response = await self._http.get(path, params={"crtfc_key": self._key, **params})
        except httpx.HTTPError as error:
            raise DartError("http", type(error).__name__) from None
        if response.status_code != 200:
            raise DartError("http", str(response.status_code))
        return response

    async def corps(self) -> list[Corp]:
        """Every listed company DART knows (about 3,900): a 3.6 MB zip holding a 30 MB XML of all filers."""
        response = await self._get("/corpCode.xml", {})
        try:
            archive = zipfile.ZipFile(io.BytesIO(response.content))
        except zipfile.BadZipFile:
            # An error comes back as a small XML/JSON body instead of the zip.
            raise DartError("corpCode", response.text[:200]) from None
        corps = []
        with archive.open(archive.namelist()[0]) as xml:
            for _, element in ElementTree.iterparse(xml):
                if element.tag != "list":
                    continue
                stock_code = (element.findtext("stock_code") or "").strip()
                if stock_code:
                    corps.append(Corp(stock_code, element.findtext("corp_code") or "", (element.findtext("corp_name") or "").strip()))
                element.clear()
        return corps

    async def key_accounts(self, corp_code: str, year: int, report: str = ANNUAL_REPORT) -> list[dict]:
        """단일회사 주요계정: both statements (CFS 연결, OFS 별도), this year and the two before. Empty when not filed."""
        body = (await self._get("/fnlttSinglAcnt.json", {"corp_code": corp_code, "bsns_year": str(year), "reprt_code": report})).json()
        status = body.get("status")
        if status == NO_DATA:
            return []
        if status != "000":
            raise DartError(str(status), body.get("message", ""))
        return body.get("list") or []
