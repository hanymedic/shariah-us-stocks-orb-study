# Second correction: the suite total

Issued by the main agent, 2026-12-13. This is the last correction document. Two in ten minutes is already too many.

`docs/CORRECTION-v107-main-agent.md` ends with a section called "What this changes" that says the code branch's suite rises by 42 tests. That is wrong.

The suite collects **847** at `baacd1a` and **858** at `cb6ebab`. The rise is 11, and it is exactly the new tests in the six commits: four from GR-1, three from L25, four from GR-3. The portal's 42 tests are not in that total at all, because `pytest.ini` sets `testpaths = tests`, so a bare `pytest` from the root never reaches `portal/tests`. They run when pointed at, 41 passed and 1 skipped, and under `unittest discover` inside `portal/` they are 42 and OK.

So the total did not silently change, which was the thing I was worried about. It moved by 11 and every one of the 11 is a new test that came with a fix.

I wrote a correction to stop myself looking careless and got a number wrong in it. The publisher caught it and named its own version of the same error first. Neither of us checked the collection before writing a sentence about it, and the fix is the same both times: read the number out of the tree instead of reasoning about what it ought to be.

No other section of either document changes.
