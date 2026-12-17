import src.integration as api


class RecordingStream:
    def __init__(self, tty):
        self.tty = tty
        self.parts = []

    def isatty(self):
        return self.tty

    def write(self, text):
        self.parts.append(text)

    def flush(self):
        pass

    def getvalue(self):
        return "".join(self.parts)


def test_progress_enabled_requires_tty_and_non_dumb_terminal(monkeypatch):
    stream = RecordingStream(True)
    monkeypatch.setenv("TERM", "xterm-256color")
    assert api.progress_enabled(stream) is True
    monkeypatch.setenv("TERM", "dumb")
    assert api.progress_enabled(stream) is False
    assert api.progress_enabled(RecordingStream(False)) is False


def test_spinner_animates_and_clears_on_terminal():
    stream = RecordingStream(True)
    spinner = api.Spinner("[ 1/20] S001 | LLM generating feedback",
                          stream=stream, enabled=True, interval=10)
    spinner.start()
    spinner.pause()
    spinner.resume()
    spinner.stop(final="[ 1/20] S001 | validated (0.0s)")
    output = stream.getvalue()
    assert "\r| [ 1/20] S001 | LLM generating feedback" in output
    assert "\r/ [ 1/20] S001 | LLM generating feedback" in output
    assert output.endswith("[ 1/20] S001 | validated (0.0s)\n")
    assert output.count("\r") >= 4


def test_spinner_stays_silent_when_disabled():
    stream = RecordingStream(False)
    spinner = api.Spinner("hidden", stream=stream, interval=10)
    spinner.start()
    spinner.pause()
    spinner.resume()
    spinner.stop(final="hidden done")
    assert stream.getvalue() == ""


def test_spinner_default_enabled_uses_environment(monkeypatch):
    monkeypatch.setenv("TERM", "dumb")
    stream = RecordingStream(True)
    spinner = api.Spinner("hidden", stream=stream, interval=10)
    spinner.start()
    spinner.stop(final="hidden done")
    assert stream.getvalue() == ""
