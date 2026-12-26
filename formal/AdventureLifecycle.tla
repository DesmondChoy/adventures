---- MODULE AdventureLifecycle ----
EXTENDS Naturals, FiniteSets

CONSTANTS
    StoryLength,
    BugStaleClientOverwrite,
    BugPrematureReveal,
    BugUnlockedSummaryFallback,
    BugNonIdempotentInitialRetry,
    BugRetainStateOnInitialSaveFailure,
    BugStaleChoice,
    BugEarlyRetirement,
    BugStaleCheckpoint,
    BugLookupAsEmpty,
    BugForgetCreationId,
    BugMissingRetry,
    BugDuplicateStart

VARIABLES
    stateInitialized, adventureId, serverChapters, dbChapters, dbComplete,
    summarySlot, summaryEverValid, bgSummaryPending, summaryReadySent,
    unsavedChapterStreamed, clientStaleOverwriteHappened, prematureRevealCrash,
    reader, lookupFailed, priorActive, creationId, committedIds, attemptsLeft,
    answered

\* One connection replacing an existing signed-in adventure. The old row
\* is separate from the set of IDs committed for the new logical start.
startVars == <<reader, lookupFailed, priorActive, creationId, committedIds, attemptsLeft>>
playVars == <<serverChapters, answered, dbChapters, dbComplete, summarySlot,
              summaryEverValid, bgSummaryPending, summaryReadySent,
              unsavedChapterStreamed, clientStaleOverwriteHappened, prematureRevealCrash>>
vars == <<stateInitialized, adventureId, startVars, playVars>>
initSavePending == reader = "saving"
dbRecords == Cardinality(committedIds)
MaxAttempts == 3

TypeOK ==
    /\ stateInitialized \in BOOLEAN
    /\ adventureId \in {"none", "assigned"}
    /\ serverChapters \in 0..(StoryLength + 1)
    /\ dbChapters \in 0..(StoryLength + 1)
    /\ dbComplete \in BOOLEAN
    /\ summarySlot \in {"empty", "fallback", "valid"}
    /\ summaryEverValid \in BOOLEAN
    /\ bgSummaryPending \in BOOLEAN
    /\ summaryReadySent \in BOOLEAN
    /\ unsavedChapterStreamed \in BOOLEAN
    /\ clientStaleOverwriteHappened \in BOOLEAN
    /\ prematureRevealCrash \in BOOLEAN
    /\ reader \in {"checking", "blocked", "ready", "saving", "retry", "blank", "playing", "stopped"}
    /\ lookupFailed \in BOOLEAN
    /\ priorActive \in BOOLEAN
    /\ creationId \in {"none", "original", "fresh"}
    /\ committedIds \subseteq {"original", "fresh"}
    /\ attemptsLeft \in 0..MaxAttempts
    /\ answered \subseteq 1..(StoryLength - 1)

Init ==
    /\ stateInitialized = FALSE
    /\ adventureId = "none"
    /\ serverChapters = 0
    /\ dbChapters = 0
    /\ dbComplete = FALSE
    /\ summarySlot = "empty"
    /\ summaryEverValid = FALSE
    /\ bgSummaryPending = FALSE
    /\ summaryReadySent = FALSE
    /\ unsavedChapterStreamed = FALSE
    /\ clientStaleOverwriteHappened = FALSE
    /\ prematureRevealCrash = FALSE
    /\ reader = "checking"
    /\ lookupFailed = FALSE
    /\ priorActive = TRUE
    /\ creationId = "none"
    /\ committedIds = {}
    /\ attemptsLeft = 0
    /\ answered = {}

\* uiManager.startAdventure and the router's active adventure lookup.
\* A player confirms the conflict only after a successful read.
CheckPreviousSave ==
    /\ reader = "checking"
    /\ reader' = "ready"
    /\ UNCHANGED <<stateInitialized, adventureId, lookupFailed, priorActive,
                   creationId, committedIds, attemptsLeft, playVars>>

PreviousLookupFails ==
    /\ reader = "checking"
    /\ lookupFailed' = TRUE
    /\ reader' = IF BugLookupAsEmpty THEN "ready" ELSE "blocked"
    /\ UNCHANGED <<stateInitialized, adventureId, priorActive, creationId,
                   committedIds, attemptsLeft, playVars>>

\* story_websocket reserves a private (ID, plan) until storage acknowledges it.
StartInitialSave ==
    /\ reader = "ready"
    /\ reader' = "saving"
    /\ creationId' = "original"
    /\ attemptsLeft' = MaxAttempts
    /\ UNCHANGED <<stateInitialized, adventureId, priorActive, committedIds, lookupFailed, playVars>>

\* A second message on the same connection, outside the first retry loop.
RetryInitialSave ==
    /\ reader = "retry"
    /\ reader' = "saving"
    /\ creationId' = IF BugForgetCreationId THEN "fresh" ELSE creationId
    /\ attemptsLeft' = MaxAttempts
    /\ UNCHANGED <<stateInitialized, adventureId, committedIds, priorActive, lookupFailed, playVars>>

\* persistence.store_state_with_retry and the start_adventure transaction.
\* Fresh IDs model broken retries. Writing the same key is idempotent.
WriteId == IF BugNonIdempotentInitialRetry /\ dbRecords > 0 THEN "fresh" ELSE creationId
CommitReplacement ==
    /\ initSavePending
    /\ attemptsLeft > 0
    /\ committedIds' = committedIds \cup {WriteId}
    /\ priorActive' = FALSE

InitialSaveAmbiguousTimeout ==
    /\ CommitReplacement
    /\ attemptsLeft' = attemptsLeft - 1
    /\ UNCHANGED <<stateInitialized, adventureId, reader, lookupFailed, creationId, playVars>>

\* The old dialog / preflight retired the previous row even if the
\* following insert failed. A transaction rolls both operations back.
InitialSaveAttemptFails ==
    /\ initSavePending
    /\ attemptsLeft > 0
    /\ attemptsLeft' = attemptsLeft - 1
    /\ priorActive' = IF BugEarlyRetirement THEN FALSE ELSE priorActive
    /\ UNCHANGED <<stateInitialized, adventureId, reader, lookupFailed, creationId,
                   committedIds, playVars>>

InitialSaveSucceeds ==
    /\ CommitReplacement
    /\ stateInitialized' = TRUE
    /\ adventureId' = "assigned"
    /\ reader' = "playing"
    /\ attemptsLeft' = 0
    /\ UNCHANGED <<lookupFailed, creationId, playVars>>

\* No client-visible progress until acknowledged. A committed row survives
\* all three missing responses and every later start on this socket.
InitialSaveExhaustsRetries ==
    /\ initSavePending
    /\ attemptsLeft = 0
    /\ reader' = IF BugMissingRetry THEN "blank" ELSE "retry"
    /\ stateInitialized' = BugRetainStateOnInitialSaveFailure
    /\ UNCHANGED <<adventureId, creationId, committedIds, priorActive,
                   lookupFailed, attemptsLeft, playVars>>

\* StateStorageService.store_state filters progress updates on is_complete.
\* A checkpoint from the previous socket can race even a lost acknowledgement.
PreviousSocketSaves ==
    /\ ~priorActive
    /\ priorActive' = BugStaleCheckpoint
    /\ UNCHANGED <<stateInitialized, adventureId, reader, lookupFailed,
                   creationId, committedIds, attemptsLeft, playVars>>

\* Only the first chapter is automatic. For each subsequent chapter record
\* which unanswered server chapter the player actually chose an option for.
GenerateChapter(validChoice) ==
    /\ stateInitialized
    /\ ~initSavePending
    /\ reader # "stopped"
    /\ serverChapters < StoryLength
    /\ serverChapters' = serverChapters + 1
    /\ answered' = IF validChoice THEN answered \cup {serverChapters} ELSE answered
    /\ dbChapters' = IF adventureId = "assigned" THEN serverChapters + 1 ELSE dbChapters
    /\ unsavedChapterStreamed' = (unsavedChapterStreamed \/ adventureId = "none")
    /\ bgSummaryPending' = IF serverChapters = 1 THEN TRUE ELSE bgSummaryPending
    /\ UNCHANGED <<stateInitialized, adventureId, dbComplete, summarySlot,
                   summaryEverValid, summaryReadySent, clientStaleOverwriteHappened,
                   prematureRevealCrash, startVars>>

AdvanceChapter == GenerateChapter(serverChapters > 0)

\* process_non_start_choice rejects Chapter 1's action at Chapter 2.
ReplayStaleChoice ==
    /\ serverChapters = 2
    /\ reader = "playing"
    /\ IF BugStaleChoice THEN GenerateChapter(FALSE) ELSE UNCHANGED vars

\* A delayed second "start" must not skip the first unanswered chapter.
ReplayLateStart ==
    /\ serverChapters = 1
    /\ reader = "playing"
    /\ IF BugDuplicateStart THEN GenerateChapter(FALSE) ELSE UNCHANGED vars

\* Generation failures end this socket. They do not offer start retries.
GenerationFails ==
    /\ reader = "playing"
    /\ serverChapters < StoryLength
    /\ reader' = "stopped"
    /\ UNCHANGED <<stateInitialized, adventureId, lookupFailed, priorActive,
                   creationId, committedIds, attemptsLeft, playVars>>

(*
 * choice_processor.py (_store_summary_safe / generate_chapter_summary_background)
 * Background chapter summary succeeds and stores a valid summary under summary_lock.
 *)
BackgroundSummarySucceeds ==
    /\ bgSummaryPending
    /\ summarySlot' = "valid"
    /\ summaryEverValid' = TRUE
    /\ bgSummaryPending' = FALSE
    /\ UNCHANGED <<
        stateInitialized, adventureId, serverChapters, dbChapters,
        dbComplete, summaryReadySent, unsavedChapterStreamed,
        clientStaleOverwriteHappened, prematureRevealCrash,
        startVars, answered
        >>

(*
 * choice_processor.py (generate_chapter_summary_background)
 * A failing duplicate/background summary task writes fallback only when no valid
 * summary exists (overwrite_existing=False). Replays bf68786 when bug flag is TRUE.
 *)
BackgroundSummaryFails ==
    /\ serverChapters >= 1
    /\ ~summaryReadySent
    /\ summarySlot' =
        IF BugUnlockedSummaryFallback THEN "fallback"
        ELSE IF summarySlot = "valid" THEN "valid"
        ELSE "fallback"
    /\ bgSummaryPending' = FALSE
    /\ UNCHANGED <<
        stateInitialized, adventureId, serverChapters, dbChapters,
        dbComplete, summaryEverValid, summaryReadySent, unsavedChapterStreamed,
        clientStaleOverwriteHappened, prematureRevealCrash,
        startVars, answered
        >>

(*
 * websocket_router.py (replays 3dfb9bd)
 * Client sends reveal_summary carrying stale client state (fewer chapters than server).
 *)
RevealSummaryWithStaleClientState ==
    /\ stateInitialized
    /\ reader = "playing"
    /\ serverChapters = StoryLength
    /\ ~summaryReadySent
    /\ IF BugStaleClientOverwrite THEN
           /\ serverChapters' = serverChapters - 1
           /\ clientStaleOverwriteHappened' = TRUE
       ELSE
           /\ UNCHANGED <<serverChapters, clientStaleOverwriteHappened>>
    /\ UNCHANGED <<
        stateInitialized, adventureId, dbChapters, dbComplete,
        summarySlot, summaryEverValid, bgSummaryPending, summaryReadySent,
        unsavedChapterStreamed, prematureRevealCrash,
        startVars, answered
        >>

(*
 * choice_processor.py (replays f4b9b11)
 * Client sends reveal_summary before CONCLUSION chapter exists.
 *)
RevealSummaryBeforeConclusion ==
    /\ stateInitialized
    /\ reader = "playing"
    /\ serverChapters < StoryLength
    /\ ~summaryReadySent
    /\ prematureRevealCrash' = (prematureRevealCrash \/ BugPrematureReveal)
    /\ UNCHANGED <<
        stateInitialized, adventureId, serverChapters, dbChapters,
        dbComplete, summarySlot, summaryEverValid, bgSummaryPending,
        summaryReadySent, unsavedChapterStreamed, clientStaleOverwriteHappened,
        startVars, answered
        >>

(*
 * choice_processor.py (handle_reveal_summary)
 * Valid reveal_summary at CONCLUSION: awaits pending tasks, appends SUMMARY chapter,
 * persists is_complete=TRUE, and sends summary_ready.
 *)
RevealSummarySucceeds ==
    /\ stateInitialized
    /\ reader = "playing"
    /\ adventureId = "assigned"
    /\ serverChapters = StoryLength
    /\ ~summaryReadySent
    /\ bgSummaryPending' = FALSE
    /\ serverChapters' = StoryLength + 1
    /\ dbChapters' = StoryLength + 1
    /\ dbComplete' = TRUE
    /\ summaryReadySent' = TRUE
    /\ summarySlot' = IF summarySlot = "empty" THEN "valid" ELSE summarySlot
    /\ summaryEverValid' = (summaryEverValid \/ (summarySlot = "empty"))
    /\ UNCHANGED <<
        stateInitialized, adventureId,
        unsavedChapterStreamed, clientStaleOverwriteHappened,
        prematureRevealCrash, startVars, answered
        >>

(*
 * choice_processor.py (handle_reveal_summary)
 * reveal_summary appends SUMMARY chapter in memory, then final save exhausts retries.
 * Does NOT send summary_ready; keeps SUMMARY chapter in memory for idempotent retry.
 *)
RevealSummarySaveFails ==
    /\ stateInitialized
    /\ reader = "playing"
    /\ adventureId = "assigned"
    /\ serverChapters = StoryLength
    /\ ~summaryReadySent
    /\ bgSummaryPending' = FALSE
    /\ serverChapters' = StoryLength + 1
    /\ summarySlot' = IF summarySlot = "empty" THEN "valid" ELSE summarySlot
    /\ summaryEverValid' = (summaryEverValid \/ (summarySlot = "empty"))
    /\ UNCHANGED <<
        stateInitialized, adventureId, dbChapters, dbComplete,
        summaryReadySent, unsavedChapterStreamed, clientStaleOverwriteHappened,
        prematureRevealCrash, startVars, answered
        >>

(*
 * choice_processor.py (handle_reveal_summary)
 * User retries reveal_summary after a failed final save: reuses the in-memory
 * SUMMARY chapter without duplicating it, saves is_complete=TRUE, sends summary_ready.
 *)
RetryRevealSummarySaveSucceeds ==
    /\ stateInitialized
    /\ reader = "playing"
    /\ adventureId = "assigned"
    /\ serverChapters = StoryLength + 1
    /\ ~summaryReadySent
    /\ dbChapters' = StoryLength + 1
    /\ dbComplete' = TRUE
    /\ summaryReadySent' = TRUE
    /\ UNCHANGED <<
        stateInitialized, adventureId, serverChapters,
        summarySlot, summaryEverValid, bgSummaryPending,
        unsavedChapterStreamed, clientStaleOverwriteHappened,
        prematureRevealCrash, startVars, answered
        >>

Done ==
    /\ (summaryReadySent \/ reader \in {"blocked", "stopped", "blank"})
    /\ UNCHANGED vars

Next ==
    \/ CheckPreviousSave
    \/ PreviousLookupFails
    \/ StartInitialSave
    \/ RetryInitialSave
    \/ InitialSaveSucceeds
    \/ InitialSaveAmbiguousTimeout
    \/ InitialSaveAttemptFails
    \/ InitialSaveExhaustsRetries
    \/ PreviousSocketSaves
    \/ AdvanceChapter
    \/ ReplayStaleChoice
    \/ ReplayLateStart
    \/ GenerationFails
    \/ BackgroundSummarySucceeds
    \/ BackgroundSummaryFails
    \/ RevealSummaryWithStaleClientState
    \/ RevealSummaryBeforeConclusion
    \/ RevealSummarySucceeds
    \/ RevealSummarySaveFails
    \/ RetryRevealSummarySaveSucceeds
    \/ Done

Spec == Init /\ [][Next]_vars

SingleRecordPerAdventure ==
    dbRecords <= 1

ServerStateAuthoritative ==
    ~clientStaleOverwriteHappened

SummaryOnlyAfterConclusion ==
    /\ ~prematureRevealCrash
    /\ summaryReadySent =>
        /\ dbComplete
        /\ dbChapters = StoryLength + 1
        /\ serverChapters = StoryLength + 1

ValidSummaryNeverClobbered ==
    ~(summaryEverValid /\ summarySlot = "fallback")

NoUnsavedChapterProgress ==
    ~unsavedChapterStreamed

\* Check failed attempts as well as the committed outcome. No earlier
\* adventure may disappear upon a failed replacement or survive a commit.
PreviousSavePreserved ==
    priorActive = (dbRecords = 0)

LookupFailureStopsStart ==
    lookupFailed => creationId = "none"

OnlyCurrentChoiceAdvances ==
    \A n \in 1..(StoryLength - 1) : n < serverChapters => n \in answered

\* Availability, not fairness: there is a path through retry, acknowledgement
\* and Chapter 1. Neither eventual service recovery nor a click is assumed.
InitialSaveRetryAvailable ==
    /\ (creationId # "none" /\ adventureId = "none" /\ ~initSavePending)
        => (reader = "retry" /\ ENABLED RetryInitialSave)
    /\ (initSavePending /\ attemptsLeft > 0) => ENABLED InitialSaveSucceeds
    /\ (reader = "playing" /\ serverChapters = 0) => ENABLED AdvanceChapter

====
