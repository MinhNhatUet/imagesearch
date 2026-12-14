"""Rule-based multi-hop query understanding over the semantic graph (no LLM).

Recognised forms (accent-insensitive):

  <what> cùng <relation> với|như <entity>     relation: giáo phận, chuỗi, thương hiệu, hệ thống,
                                               nhóm, loại, tỉnh, thành phố, địa phương
  <what> ở|tại|thuộc [tỉnh|thành phố|tp] <province or city> [<modifier>]
  <what> thuộc|của|trong <giáo phận|gp|tgp|chuỗi|thương hiệu|hệ thống> <name> [<modifier>]
  <what> [ở|tại] <region> [<modifier>]          region: miền Bắc / Bắc Bộ, miền Trung, Tây Nguyên,
                                               miền Nam / Nam Bộ, miền Tây, đồng bằng sông Hồng
                                               (gazetteer.REGIONS: region -> provinces)

  <what> [của] con cháu|hậu duệ|dòng dõi|cháu|chắt|con [của] [vua|chúa|hoàng đế] <person>
                                               person -> descendants (CHILD_OF, Wikidata P22) ->
                                               places named for them (COMMEMORATES, Wikipedia)

"<adjective> nhất" in <what> ("to nhất", "lớn nhất", "cao nhất") does not restrict: the entities
of the set whose own page title calls them that (graph SUPERLATIVE edges) are ranked first.

"ở / tại / thuộc / của / trong" are found as words of the typed query: with accents only
the accented spelling counts ("ô tô" is not "ở"); a word typed without accents ("o", "tai")
counts as a candidate, and the candidate followed by a known place or group name wins.
Words after the place or group name ("ban đêm", "nhìn từ trên cao") stay in the text that
ranks the images. When <what> contains the full name of an entity the graph does not place
there, the query falls back to plain search: a typed name is trusted over a missing edge.

Each form resolves to a set of entities plus the evidence path that justifies
each one. The search then restricts retrieval to images of those entities and
ranks them with <what>. A form whose anchor cannot be resolved returns None and
the query falls back to plain search, so nothing is invented.

Relations and the predicates they follow:
  giáo phận / chuỗi / thương hiệu / hệ thống  entity -MEMBER_OF-> m <-MEMBER_OF- other
  nhóm / loại                                 entity -INSTANCE_OF-> g <-INSTANCE_OF- other
  tỉnh / thành phố / địa phương               entity -LOCATED_IN-> p <-LOCATED_IN- other
  ở / tại / thuộc <place>                     place <-LOCATED_IN- entity
  thuộc <giáo phận|chuỗi ...> <name>          member <-MEMBER_OF- entity            (one hop)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from ..graph.store import GraphStore
from .entities import EntityLinker, fold
from .hop_common import BURIAL, LEVEL, Plan, RELATIONS, RELATION_FORMS, SAME_AS
from .hop_index import _Index
from .hop_kinds import _Kinds
from .hop_narrow import _Narrow
from .hop_connectors import ConnectorGuesser
from .hop_paraphrase import normalize
from .hop_places import _Places
from .hop_relations import _Relations
from .hop_common import *  # noqa: F401,F403  re-exported: callers import them from search.multihop
from .hop_common import _capital_runs  # noqa: F401  (graph builders)


class MultiHop(_Index, _Places, _Kinds, _Relations, _Narrow):
    def __init__(self, store: GraphStore, linker: EntityLinker, encoder=None):
        self.store = store
        self.linker = linker
        # unknown connector words by embedding (hop_connectors.py); None = rules only
        self.guesser = ConnectorGuesser(encoder) if encoder is not None else None
        self._index_places(store)
        self._index_groups(store)
        self._index_admin(store)
        self._index_names(store)

    def plan(self, query: str, tenant: str, guess: bool = True) -> Plan | None:
        plan = self._plan_rules(query, tenant)
        if plan is None and guess and self.guesser is not None:
            text = normalize(query)
            named = self._named_words(text)
            # no name linked = no anchor a guessed connector could lead to: skip the encoder call, which made the
            # image branch miss its 150 ms deadline on descriptive queries (08/12: single/visual 0.58 -> 0.45)
            for rewrite in self.guesser.rewrites(text, named) if named else []:
                if (plan := self._plan_rules(rewrite, tenant)) is not None:
                    break
        return plan

    def _named_words(self, text: str) -> set[int]:
        """Indexes of the words of text inside an entity name the linker finds: a guessed connector never
        replaces part of a name. The whole text being one name blocks every word."""
        if self.linker.heads(text) or self.linker.named_by(text):
            return set(range(len(text.split())))
        spans, pos = [], 1  # each word's character span in the padded folded text link() uses
        for i, w in enumerate(text.split()):
            for f in fold(w).split():
                spans.append((pos, pos + len(f), i))
                pos += len(f) + 1
        return {i for link in self.linker.link(text) for a, b, i in spans if a < link.end and link.start < b}

    def _plan_rules(self, query: str, tenant: str) -> Plan | None:
        # leading tokens with a digit name no kind ("3 nhà thờ ở ...", a benchmark's cold-string token)
        query = re.sub(r"^(?:\S*\d\S*\s+)+", "", query.strip())
        query = normalize(query)  # "Huế có những nhà thờ nào" -> "nhà thờ ở Huế" (hop_paraphrase.py)
        query = self._name_the_king(query)
        query = BURIAL.sub("lăng mộ", query)  # "nơi chôn cất cháu vua Gia Long" asks for tombs, not residences (29/11)
        text = fold(query)
        m = SAME_AS.match(text)
        plan = None
        if m:
            plan = self._same_as(m.group("what"), RELATIONS[m.group("rel")], m.group("anchor"), tenant,
                                 LEVEL.get(m.group("rel"), "any"))
        else:
            plan = self._near(query, tenant) or self._descendants(query, tenant) or self._dynasty(query, tenant) \
                or self._of_person(query, tenant) \
                or self._in_member(query, tenant) \
                or self._in_place_query(query, tenant) or self._in_region(query, tenant)
            if plan is None and RELATION_FORMS:
                plan = self._by_year(query) or self._by_org(query, tenant) or self._by_address(query, tenant)
            if plan is None:
                plan = self._by_kind(query, tenant) or self._by_brand(query) or self._kind_has(query, tenant)
            if plan is None and text in self.class_values:  # the query is the class ("di tích quốc gia đặc biệt")
                plan = Plan("by_class", text, set(self.all_entities))
            if plan is not None and self._names_elsewhere(plan, query):
                plan = None
        if m and plan is not None and plan.anchor:
            typed = self._original_words(query, m.group("what"))
            head = " ".join(plan.anchor.split()[:len(typed.split())])
            if typed and typed == fold(typed) and fold(head) == typed and head.lower() != typed:
                # unaccented "tuong cung tinh voi tuong dai X": the anchor's own name gives the accents (tượng, not tường)
                query = query.replace(typed, head.lower(), 1)
        if plan is not None:
            self._prefer_superlative(plan, tenant)
            if not self._by_class_value(plan):
                self._narrow_by_type(plan, tenant, query)
            self._narrow_to_brand(plan)
            plan.what = self._original_words(query, plan.what)
        return plan


@dataclass
class Route:
    parts: list[str]                # the intents shown to the user
    texts: list[str]                # texts searched: whole query first, then each part (if split)
    plans: list[Plan | None]        # graph plan per text; None = unrestricted search


def route(query: str, hop: MultiHop | None, tenant: str, protected: tuple[str, ...] = (),
          split_intents: bool = True) -> Route:
    """Decide how a query is searched: split into intents and/or restricted by the graph.

    Order (measured on testset_intents_v1, doc section 8.11):
      1. Split on connectors and plan each part.
      2. Plan the whole query.
      3. A whole-query plan wins when no part has a plan, or only the last part has one: the
         constraint ends the sentence and applies to all of it ("nhà thờ và chùa ở Nam Định").
      4. Otherwise, when some part has a plan, each part keeps its own plan and the whole query
         is searched unrestricted as the usual hedge ("nhà thờ ở Nam Định và chùa ở Thái Bình",
         "nhà thờ cùng giáo phận với Phú Nhai và Chùa Trấn Quốc").
    A whole-query plan is dropped when its <what> names an entity outside the set (MultiHop.plan),
    which sends "Chùa Trấn Quốc và nhà thờ ở Nam Định" to per-part plans.
    """
    from . import intents
    parts = intents.split(query, protected) if split_intents else [query]
    # connector guessing (hop_connectors.py) only for a query that is one intent: a guessed whole-query plan
    # would swallow the parts of "A và B" (testset_chot multi 0.996 -> 0.954 with it, 08/12)
    part_plans = [hop.plan(p, tenant, guess=False) for p in parts] if hop is not None and len(parts) > 1 else [None] * len(parts)
    whole = hop.plan(query, tenant, guess=len(parts) == 1) if hop is not None else None
    planned = [n for n, p in enumerate(part_plans) if p is not None]
    # the last part's place applies to all only when the parts before it are kinds ("nhà thờ và chùa ở Nam Định"),
    # not a description of their own ("mặc niệm bên mộ liệt sĩ hoặc biet thu co so 1 hung vuong", 28/11)
    shared = whole is not None and whole.kind.startswith(("in_place", "in_region", "in_member")) \
        and all(len(p.split()) <= 3 for p in parts[:-1])
    if whole is not None and (not planned or (planned == [len(parts) - 1] and shared)):
        text = whole.what if whole.kind in ("same_as", "near") and whole.what else query
        return Route([query], [text], [whole])
    if planned:
        texts = [query] + [p.what if p is not None and p.kind in ("same_as", "near") and p.what else part
                           for part, p in zip(parts, part_plans)]
        return Route(parts, texts, [None] + part_plans)
    return Route(parts, [query] + (parts if len(parts) > 1 else []), [None] * (1 + (len(parts) if len(parts) > 1 else 0)))
