import assert from "node:assert/strict";
import test from "node:test";

import { shouldRefreshSelected } from "../web/assets/polling.mjs";

test("refreshes the inspector when preparation becomes ready", () => {
  assert.equal(shouldRefreshSelected("preparing", "ready"), true);
});

test("keeps refreshing while processing is active", () => {
  assert.equal(shouldRefreshSelected("queued", "preparing"), true);
  assert.equal(shouldRefreshSelected("transcription_queued", "transcribing"), true);
  assert.equal(shouldRefreshSelected("transcribing", "transcribed"), true);
  assert.equal(shouldRefreshSelected("diarization_queued", "diarizing"), true);
  assert.equal(shouldRefreshSelected("diarizing", "diarized"), true);
  assert.equal(shouldRefreshSelected("analysis_queued", "analyzing"), true);
  assert.equal(shouldRefreshSelected("analyzing", "analyzed"), true);
});

test("does not recreate a settled inspector on every poll", () => {
  assert.equal(shouldRefreshSelected("ready", "ready"), false);
  assert.equal(shouldRefreshSelected(undefined, "ready"), false);
  assert.equal(shouldRefreshSelected("preparing", "preparing"), false);
  assert.equal(shouldRefreshSelected("transcribing", "transcribing"), false);
  assert.equal(shouldRefreshSelected("diarizing", "diarizing"), false);
});
