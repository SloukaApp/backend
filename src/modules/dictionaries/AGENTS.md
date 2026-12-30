# Unified dictionary
Own all local dictionary mappings and writes. The offline importer calls DictionaryService
through its DTOs and public errors. Shared pure helpers for keys and grammar decoding live
in normalization.py and grammar.py. No dependency on importer, HTTP or search.
Each published release is an immutable, complete dictionary. Keep stable word identities,
ordered original definitions grouped by sense, grammatical readings and source provenance.
Guard publication and rollback against stale predecessors. Never expose partial builds.
Only the read-only search projection may access mappings from another module.
Exercise publication, interruption, rollback, corrections and stable IDs on migrated PostgreSQL.
