"""How the launcher window splits a command's output into log and status lines."""

from fapiwhack.ui.launcher import Launcher


class Label:
    def __init__(self):
        self.texts = []

    def configure(self, text):
        self.texts.append(text)


def feed(chunks):
    launcher = Launcher.__new__(Launcher)  # no Tk window needed
    lines = []
    launcher.write = lambda text, tag=None: lines.append(text)
    launcher.live = Label()
    launcher.pending = ""
    for chunk in chunks:
        launcher.pending += chunk
        launcher._flush()
    launcher._flush(final=True)
    return lines, launcher.live.texts


def test_lines_go_to_the_log_and_redrawn_lines_to_the_status():
    # Windows children end lines with \r\n, which can split across two reads.
    lines, status = feed(["first\r", "\nsecond\r\n", "  waiting 1   \r",
                          "  waiting 2   \r", "\r\nlast"])
    assert lines == ["first", "second", "last"]
    assert status == ["waiting 1", "waiting 2"]
