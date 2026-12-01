"""Common Voice import for the dialect speech benchmark and fine-tune (NFR-11)."""

from babbel.evals.asr_tools import common_voice_rows, common_voice_test_speakers


def _clip(client, path, sentence="Ik ben gevallen.", **extra):
    return {"client_id": client, "path": path, "sentence": sentence, **extra}


def test_nfr11_rows_pseudonymise_speakers_and_keep_sentence():
    rows = common_voice_rows({"train": [_clip("aaa", "1.mp3", age="seventies", accents="Vlaams"),
                                        _clip("bbb", "2.mp3"), _clip("aaa", "3.mp3")]})
    assert [r["speaker"] for r in rows] == ["CV001", "CV002", "CV001"]
    assert all(r["recording"] == r["speaker"] for r in rows)
    assert rows[0]["reference"] == "Ik ben gevallen."
    assert rows[0]["age"] == "seventies" and rows[0]["accents"] == "Vlaams"
    assert "aaa" not in str(rows)  # the Common Voice client id never reaches the manifest


def test_nfr11_clip_in_several_tsvs_kept_once_under_its_split():
    rows = common_voice_rows({"validated": [_clip("a", "1.mp3"), _clip("b", "2.mp3")],
                              "test": [_clip("a", "1.mp3")]})
    assert [(r["source"], r["cv_split"]) for r in rows] == [("1.mp3", "test"), ("2.mp3", "validated")]


def test_nfr11_clips_without_sentence_or_path_dropped():
    rows = common_voice_rows({"train": [_clip("a", "1.mp3", sentence=" "), _clip("a", "")]})
    assert rows == []


def test_nfr11_test_speakers_never_also_in_train():
    rows = common_voice_rows({"train": [_clip("a", "1.mp3")],
                              "test": [_clip("a", "2.mp3"), _clip("b", "3.mp3")]})
    assert common_voice_test_speakers(rows) == ["CV002"]
