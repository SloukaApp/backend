# Dictionary responses for Android and iOS

Each UTF-8 file contains one synthetic HTTP 200 JSON body. Use these files directly
in decoder tests. The UUIDs, source records and article text are examples only.
Requests below are GETs under `/api/v1` with a confirmed account.

| Response | Request | What to check |
| --- | --- | --- |
| [lookup.json](lookup.json) | `/words?query=каса&limit=20&offset=0` | Three words. The two readings of каса́ II belong to one result. |
| [detail.json](detail.json) | `/words/019b0000-0000-7000-8000-000000000002` | The second result. One sense has two definitions with separate sources. |
| [detail_morphology.json](detail_morphology.json) | `/words/019b0000-0000-7000-8000-000000000003` | The third result, ка́са, has forms, a null preview in lookup and no senses. |
| [lookup_empty.json](lookup_empty.json) | `/words?query=снеж` | Show suggestions even when `items` is empty. |
| [translate.json](translate.json) | `/translate?query=коса&page=1` | Russian to Belarusian, with an example and separate upstream pagination. |

Use `id` to open a result. Preserve stress marks and homonym numbers for display.
In the synonym group, літо́ўка has a link target outside this sample. The ambiguous
каса́ has `word_id: null` and should be displayed without a link.

Run `uv run pytest -q tests/test_word_contract_fixtures.py` from the backend root.
