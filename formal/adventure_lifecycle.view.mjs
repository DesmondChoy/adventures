export const title = "Adventure progress, retries and summary reveal";

export const colors = {
  init: "blue",
  playing: "teal",
  summary: "purple",
  done: "yellow",
  broken: "pink",
};

const conclusion = 3; // StoryLength in all AdventureLifecycle configs.

function size(set) {
  return set.size ?? set.length;
}

function violation(v) {
  if (size(v.committedIds) > 1) return "Duplicate adventure rows created";
  if (v.lookupFailed && v.creationId !== "none") return "Started after failed lookup";
  if (!v.priorActive && !size(v.committedIds)) return "Previous save lost";
  if (v.priorActive && size(v.committedIds)) return "Old socket reopened a retired save";
  if (v.reader === "blank") return "No retry after failed save";
  if (v.clientStaleOverwriteHappened) return "Stale client overwrote conclusion";
  if (v.prematureRevealCrash) return "Reveal crashed before conclusion";
  if (v.summaryEverValid && v.summarySlot === "fallback") return "Valid summary clobbered";
  if (v.unsavedChapterStreamed) return "Chapter streamed without DB record";
  if (size(v.answered) + 1 < Math.min(v.serverChapters, conclusion)) {
    return "Advanced without answering the current chapter";
  }
}

export function state(v) {
  const error = violation(v);
  if (error) return error;
  if (v.summaryReadySent) return "Summary ready";
  switch (v.reader) {
    case "checking": return "Checking previous progress";
    case "blocked": return "Lookup failed, previous save preserved";
    case "ready": return "Replacement confirmed";
    case "saving": return size(v.committedIds) ? "Awaiting acknowledgement" : "Saving new adventure";
    case "retry": return size(v.committedIds) ? "Retry available after lost acknowledgement" : "Retry available, previous save preserved";
    case "stopped": return "Generation stopped, return home to resume";
  }
  if (v.serverChapters === 0) return "Adventure created";
  if (v.serverChapters === conclusion) return "Conclusion ready";
  if (v.serverChapters > conclusion) return "Summary built, retry save";
  return `Chapter ${v.serverChapters}${v.bgSummaryPending ? " (summary pending)" : ""}`;
}

export function group(v) {
  if (violation(v)) return "broken";
  if (v.summaryReadySent || ["stopped", "blocked"].includes(v.reader)) return "done";
  if (v.serverChapters >= conclusion) return "summary";
  if (v.serverChapters >= 1) return "playing";
  return "init";
}

export function step(action) {
  switch (action) {
    case "CheckPreviousSave":
      return "player confirms replacement";
    case "PreviousLookupFails":
      return "previous save lookup fails";
    case "StartInitialSave":
      return "server reserves a creation ID";
    case "RetryInitialSave":
      return "reader retries on the same socket";
    case "InitialSaveAttemptFails":
      return "save fails before commit";
    case "InitialSaveAmbiguousTimeout":
      return "save commits but acknowledgement times out";
    case "InitialSaveSucceeds":
      return "server receives the saved adventure ID";
    case "InitialSaveExhaustsRetries":
      return "all three attempts time out or fail";
    case "PreviousSocketSaves":
      return "previous socket sends a checkpoint";
    case "GenerateChapter":
    case "AdvanceChapter":
      return "next chapter generated";
    case "ReplayStaleChoice":
      return "Chapter 1 choice arrives during Chapter 2";
    case "ReplayLateStart":
      return "another start arrives after Chapter 1";
    case "GenerationFails":
      return "generation fails after the initial save";
    case "BackgroundSummarySucceeds":
      return "background chapter summary succeeds";
    case "BackgroundSummaryFails":
      return "background summary task fails";
    case "RevealSummaryWithStaleClientState":
      return "reveal arrives with stale client chapters";
    case "RevealSummaryBeforeConclusion":
      return "reveal arrives before conclusion";
    case "RevealSummarySucceeds":
      return "summary built and saved";
    case "RevealSummarySaveFails":
      return "final summary save fails";
    case "RetryRevealSummarySaveSucceeds":
      return "retry final summary save succeeds";
    case "Done":
      return null;
    default:
      return action;
  }
}
