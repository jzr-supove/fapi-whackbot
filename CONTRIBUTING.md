# Contributing

Bug reports and pull requests are welcome.

## Reporting a problem

Open an issue with the output of `python run.py doctor` and, for detection
problems, `captures/verify.png` from `python run.py verify`. Most problems come
from the search box or banner region, and the picture shows both.

## Making a change

```bash
git clone https://github.com/jzr-supove/fapi-whackbot
cd fapi-whackbot
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt pytest
python -m pytest tests
```

- Keep pull requests focused on one change.
- Add a test for behaviour changes. Detection changes should be checked against
  the real-gameplay crops in `tests/fixtures/`; add a new crop if the case
  isn't covered.
- Don't commit `config.json`, `reference/`, `templates/` or `captures/`. They
  are specific to your screen and are already in `.gitignore`.
- CI runs the tests on Windows with Python 3.10 and 3.13.
