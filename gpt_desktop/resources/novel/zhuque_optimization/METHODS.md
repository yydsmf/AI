# Zhuque Optimization Adapter

This adapter packages the original editing guidance and references from the
pinned upstream revisions listed in `THIRD_PARTY_NOTICES.md`. The source files
remain unchanged; the adapter selects the relevant source sections for each
stage and combines them with the task contract below.

## Runtime Mapping

The existing chapter button runs two sequential requests through the currently
selected provider, model, and proxy settings:

1. Run the bundled `story-deslop` deterministic checks on the complete source
   chapter. Send the whole chapter, Zhuque risk segments, scan findings, and
   selected style profile to the structure stage. This stage must change
   paragraph organization. The adapter derives paragraph-change records from
   the two drafts and rejects responses without verifiable regrouping. It does
   not rely on the model to quote both drafts back verbatim.
2. Scan the structural candidate and pass it, together with the original text,
   structure review, Zhuque segments, and style profile, to the expression
   stage. Apply `Humanizer-zh` and the expression layer of `story-deslop` to the
   structured candidate.
3. Scan and normalize the expression candidate, then show one full comparison
   between the original chapter and final candidate. Keep the existing preview
   confirmation as the authorization boundary before changing the chapter.

The original vendored files remain unchanged. The adapter selects the relevant
upstream material for each stage and omits the generic detector-disclaimer and
no-op-preservation wording from the expression request because those statements
conflict with this feature's configured de-AI editing task. Provider selection,
transport compatibility, chapter identity checks, preview confirmation, and
chapter saving remain owned by the desktop app.
