"""The AI assistant (v2 phase 3).

    llm.py          the model server (self-hosted Ollama) and a canned stand-in
    guard.py        what the model may see, and how untrusted text is framed
    tasks.py        each kind of job: prompt, schema, checks, what it changes
    jobs.py         the queue, limits, retries and the worker thread
    duplicates.py   fuzzy duplicate detection (no model)
    calibration.py  does the score predict people's decisions (no model)
    evals.py        the evaluation set: `python -m app.cli ai-eval`
"""
