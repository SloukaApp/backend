"""Read-only projections of one immutable dictionary release."""

from uuid import UUID

from sqlalchemy import String, exists, literal, select, tuple_, union
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.dictionaries.grammar import grammar_features
from src.modules.dictionaries.models import (
    ActiveRelease,
    ArticlePart,
    Definition,
    DefinitionPart,
    Release,
    ReleaseSource,
    SourceRecord,
    Spelling,
    SynonymMember,
    WordForm,
    WordVersion,
)
from src.modules.dictionaries.normalization import accented_key, lookup_key, synonym_key
from src.modules.search.dto import (
    DefinitionExample,
    Reading,
    SynonymGroup,
    SynonymResult,
    WordDefinition,
    WordDetail,
    WordFormResult,
    WordPage,
    WordQuery,
    WordSense,
    WordSource,
    WordSummary,
)

_PRIORITY = {"lemma": 0, "variant": 1, "form": 2, "synonym": 3}
_SUGGESTION_LIMIT = 5


async def active_release_id(session: AsyncSession) -> UUID | None:
    return await session.scalar(
        select(Release.id).join(ActiveRelease).where(Release.state == "ready")
    )


async def _suggestions(session: AsyncSession, release_id: UUID, key: str) -> list[str]:
    if not key:
        return []
    prefixes = union(
        select(WordVersion.lemma.label("spelling")).where(
            WordVersion.release_id == release_id, WordVersion.key.startswith(key, autoescape=True)
        ),
        select(Spelling.spelling).where(
            Spelling.release_id == release_id, Spelling.key.startswith(key, autoescape=True)
        ),
    ).subquery()
    return list(
        await session.scalars(
            select(prefixes.c.spelling).order_by(prefixes.c.spelling).limit(_SUGGESTION_LIMIT)
        )
    )


async def lookup(session: AsyncSession, release_id: UUID, data: WordQuery) -> WordPage:
    key = lookup_key(data.query)
    accented = accented_key(data.query)
    # UNION removes repeated readings from different sources, but keeps different
    # grammatical interpretations of the same spelling.
    missing = literal(None, String)
    direct = union(
        select(
            WordVersion.word_id,
            WordVersion.lemma.label("spelling"),
            literal("lemma").label("kind"),
            missing.label("paradigm"),
            missing.label("form_tag"),
        ).where(WordVersion.release_id == release_id, WordVersion.key == key),
        select(Spelling.word_id, Spelling.spelling, literal("variant"), SourceRecord.tag, missing)
        .join(SourceRecord)
        .where(Spelling.release_id == release_id, Spelling.key == key),
        select(WordForm.word_id, WordForm.spelling, literal("form"), SourceRecord.tag, WordForm.tag)
        .join(SourceRecord)
        .where(WordForm.release_id == release_id, WordForm.key == key),
    ).cte("direct")
    # Some Klyshka members (e.g. пёс) have no standalone lexical record.
    # Surface the owning group if no lemma or spelling already links to it. An unrelated
    # inflection with the same spelling must not hide the group.
    hits = union(
        select(direct),
        select(
            SynonymMember.word_id, SynonymMember.spelling, literal("synonym"), missing, missing
        ).where(
            SynonymMember.release_id == release_id,
            SynonymMember.key == key,
            ~exists(select(direct.c.word_id).where(direct.c.kind.in_(("lemma", "variant")))),
        ),
    ).subquery()
    defined = exists().where(
        Definition.release_id == release_id, Definition.word_id == WordVersion.word_id
    )
    rows = await session.execute(
        select(WordVersion, defined, hits.c.kind, hits.c.spelling, hits.c.paradigm, hits.c.form_tag)
        .join(hits, hits.c.word_id == WordVersion.word_id)
        .where(WordVersion.release_id == release_id)
        .order_by(hits.c.spelling, hits.c.paradigm, hits.c.form_tag)
    )

    words: dict[UUID, WordSummary] = {}
    with_definitions: set[UUID] = set()
    for word, has_definition, kind, spelling, paradigm, form_tag in rows:
        if word.word_id not in words:
            words[word.word_id] = WordSummary(
                id=word.word_id,
                lemma=word.lemma,
                homonym=word.homonym,
                part_of_speech=word.part_of_speech,
                preview=word.preview,
                matches=[],
            )
            if has_definition:
                with_definitions.add(word.word_id)
        words[word.word_id].matches.append(
            Reading(
                kind=kind,
                spelling=spelling,
                tag=form_tag if form_tag is not None else paradigm,
                features=grammar_features(paradigm, form_tag or "") if paradigm is not None else {},
            )
        )

    # Only exact index hits reach Python. Use the same Unicode rules as the
    # importer for stress comparisons, independently of the database collation.
    def priority(match: Reading) -> tuple[int, bool]:
        return _PRIORITY[match.kind], accented != key and accented_key(match.spelling) != accented

    for item in words.values():
        item.matches.sort(key=priority)
    ranked = sorted(
        words.values(),
        key=lambda item: (
            priority(item.matches[0]),
            item.id not in with_definitions,
            lookup_key(item.lemma),
            item.homonym or "",
            item.id,
        ),
    )
    # Keep the primary list restricted to real readings when the input is
    # also an inflection (мары is a member of the павозка synonym group).
    readings = [item for item in ranked if item.matches[0].kind != "synonym"]
    suggestions: list[str] = []
    if not ranked:
        suggestions = await _suggestions(session, release_id, key)
    elif readings and len(readings) < len(ranked):
        suggestions = list(
            dict.fromkeys(item.lemma for item in ranked if item.matches[0].kind == "synonym")
        )[:_SUGGESTION_LIMIT]
        ranked = readings
    return WordPage(
        query=data.query,
        items=ranked[data.offset : data.offset + data.limit],
        total=len(ranked),
        limit=data.limit,
        offset=data.offset,
        suggestions=suggestions,
    )


async def _sources(session: AsyncSession, release_id: UUID, word_id: UUID) -> dict[int, WordSource]:
    records = await session.execute(
        select(SourceRecord, ReleaseSource)
        .join(ReleaseSource)
        .where(SourceRecord.release_id == release_id, SourceRecord.word_id == word_id)
        .order_by(SourceRecord.record_no)
    )
    sources = {
        record.record_no: WordSource(
            source=record.source,
            version=source.version,
            attribution=source.attribution,
            locator=record.locator,
            lemma=record.lemma,
            homonym=record.homonym,
            grammar=record.grammar,
            part_of_speech=record.part_of_speech,
            tag=record.tag,
            features=grammar_features(record.tag) if record.tag is not None else {},
            labels=[],
            phrases=[],
            related=[],
        )
        for record, source in records
    }
    parts = await session.scalars(
        select(ArticlePart)
        .where(ArticlePart.release_id == release_id, ArticlePart.word_id == word_id)
        .order_by(ArticlePart.record_no, ArticlePart.position)
    )
    for part in parts:
        source = sources[part.record_no]
        if part.kind == "label":
            source.labels.append(part.text)
        elif part.kind == "phrase":
            source.phrases.append(part.text)
        else:
            source.related.append(part.text)
    return sources


async def _senses(
    session: AsyncSession, release_id: UUID, word_id: UUID, sources: dict[int, WordSource]
) -> list[WordSense]:
    rows = await session.execute(
        select(Definition, DefinitionPart)
        .outerjoin(DefinitionPart)
        .where(Definition.release_id == release_id, Definition.word_id == word_id)
        .order_by(
            Definition.sense_no, Definition.record_no, Definition.position, DefinitionPart.part_no
        )
    )
    senses: list[WordSense] = []
    previous: tuple[int, int] | None = None
    for definition, part in rows:
        if not senses or senses[-1].number != definition.sense_no:
            senses.append(WordSense(number=definition.sense_no, definitions=[]))
        identity = definition.record_no, definition.position
        if identity != previous:
            source = sources[definition.record_no]
            senses[-1].definitions.append(
                WordDefinition(
                    source=source.source,
                    locator=source.locator,
                    text=definition.text,
                    number=definition.number,
                    labels=[],
                    notes=[],
                    examples=[],
                    reference=definition.reference,
                    reference_number=definition.reference_number,
                )
            )
            previous = identity
        if part is None:
            continue
        entry = senses[-1].definitions[-1]
        if part.kind == "example":
            entry.examples.append(DefinitionExample(text=part.text, citation=part.citation))
        elif part.kind == "label":
            entry.labels.append(part.text)
        else:
            entry.notes.append(part.text)
    return senses


def _synonym_targets(member: SynonymMember, stresses: dict[UUID, set[str]]) -> set[UUID]:
    accented = accented_key(member.spelling)
    if accented == member.key:
        return set(stresses)
    # Prefer explicit stress over an unmarked heading, but never guess between homonyms.
    exact = {target for target, marks in stresses.items() if accented in marks}
    return exact or {target for target, marks in stresses.items() if not marks}


async def _synonyms(
    session: AsyncSession, release_id: UUID, word_id: UUID, keys: set[str]
) -> list[SynonymGroup]:
    # A reverse match brings in its whole group, never other groups from the
    # same article. The source order includes the headword.
    group = SynonymMember.word_id, SynonymMember.record_no, SynonymMember.group_no
    groups = select(*group).where(SynonymMember.release_id == release_id)
    members = (
        await session.execute(
            select(SynonymMember, SourceRecord)
            .join(SourceRecord)
            .where(
                SynonymMember.release_id == release_id,
                tuple_(*group).in_(
                    union(
                        groups.where(SynonymMember.word_id == word_id),
                        groups.where(SynonymMember.key.in_(keys)),
                    )
                ),
            )
            .order_by(*group, SynonymMember.position)
        )
    ).all()
    if not members:
        return []

    member_keys = {member.key for member, _ in members}
    targets = await session.execute(
        union(
            select(WordVersion.key, WordVersion.word_id, WordVersion.lemma).where(
                WordVersion.release_id == release_id, WordVersion.key.in_(member_keys)
            ),
            select(Spelling.key, Spelling.word_id, Spelling.spelling).where(
                Spelling.release_id == release_id, Spelling.key.in_(member_keys)
            ),
        )
    )
    # An unmarked variant must not cancel a known stress for the same word and key.
    stresses: dict[str, dict[UUID, set[str]]] = {}
    for key, target_id, spelling in targets:
        marks = stresses.setdefault(synonym_key(spelling), {}).setdefault(target_id, set())
        if (accented := accented_key(spelling)) != key:
            marks.add(accented)

    result: dict[tuple[UUID, int, int], SynonymGroup] = {}
    matches: dict[tuple[UUID, int, int], bool] = {}
    for member, record in members:
        identity = member.word_id, member.record_no, member.group_no
        # A capitalized source label may be a common noun. The reverse would
        # incorrectly attach, for example, галі́на (branch) to the name Галі́на.
        readings = stresses.get(synonym_key(member.spelling)) or stresses.get(member.key, {})
        candidates = _synonym_targets(member, readings)
        if word_id in readings:
            # An unknown stress allows the group even if a stronger link exists elsewhere.
            compatible = not readings[word_id] or word_id in candidates
            matches[identity] = matches.get(identity, False) or compatible
        if identity not in result:
            result[identity] = SynonymGroup(
                source=record.source, locator=record.locator, members=[]
            )
        result[identity].members.append(
            SynonymResult(
                spelling=member.spelling,
                label=member.label,
                word_id=next(iter(candidates)) if len(candidates) == 1 else None,
            )
        )
    # Preserve direct groups without an explicit headword as well.
    return [g for identity, g in result.items() if matches.get(identity, identity[0] == word_id)]


async def detail(session: AsyncSession, release_id: UUID, word_id: UUID) -> WordDetail | None:
    word = await session.get(WordVersion, (release_id, word_id))
    if word is None:
        return None

    sources = await _sources(session, release_id, word_id)
    variants = await session.execute(
        select(Spelling.spelling, Spelling.key)
        .where(Spelling.release_id == release_id, Spelling.word_id == word_id)
        .order_by(Spelling.record_no, Spelling.position)
    )
    spellings = dict(variants.all())
    forms = await session.scalars(
        select(WordForm)
        .where(WordForm.release_id == release_id, WordForm.word_id == word_id)
        .order_by(WordForm.record_no, WordForm.position)
    )
    return WordDetail(
        id=word.word_id,
        lemma=word.lemma,
        homonym=word.homonym,
        part_of_speech=word.part_of_speech,
        sources=list(sources.values()),
        spellings=list(spellings),
        forms=[
            WordFormResult(
                spelling=form.spelling,
                tag=form.tag,
                variant=form.variant,
                kind=form.kind,
                features=grammar_features(sources[form.record_no].tag or "", form.tag),
                locator=sources[form.record_no].locator,
            )
            for form in forms
        ],
        senses=await _senses(session, release_id, word_id, sources),
        synonyms=await _synonyms(session, release_id, word_id, {word.key, *spellings.values()}),
    )
