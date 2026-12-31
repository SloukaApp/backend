# Offline dictionary compiler
Read only the relevant files once. Do not index the checkout, caches or generated data.
Use src.modules.dictionaries.dto for immutable facts and .normalization for shared keys.
Adapters consume pinned local files and preserve original display spellings, source locators,
ordering, label and example ownership, grouping and ambiguity. Never silently skip records.
Keep parsing, joining, classifier inference and training outside DB transactions and HTTP.
Only the CLI opens a UnitOfWork per batch or release operation. Use DictionaryService for writes.
Test against representative fixtures and count all accepted/rejected records in full scans.
Keep large inputs and local reports under ignored var/. Never commit downloaded corpora.
