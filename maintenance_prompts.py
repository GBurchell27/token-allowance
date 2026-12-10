MAINTENANCE_PROMPTS = (
    (
        "Check docs for broken references",
        "Do a quick, read-only pass over the main README and up to two linked project docs. "
        "Compare local links, file paths, and setup commands with the current files, scripts, "
        "and manifests. Return up to three confirmed issues with file locations and suggested "
        "fixes, or say if you found none. Flag anything you could not verify.",
    ),
    (
        "Write a project handoff",
        "Using read-only project access, write a short handoff for my next session from project files, open "
        "changes, and recent history if available. Summarize what is in progress, what has been "
        "verified, and the next concrete step. Cite the relevant files and distinguish open "
        "questions from confirmed blockers. Keep the handoff in this chat.",
    ),
    (
        "Fix verified documentation drift",
        "Compare the main setup and usage docs with current entry points, scripts, and config "
        "examples. Fix up to three verified discrepancies in documentation only and preserve "
        "existing edits. Check the local references you changed "
        "and summarize the fixes and anything you could not verify.",
    ),
    (
        "Add one regression test",
        "Look for one missing regression test around a recent fix or an important edge case "
        "in the existing test suite. If the expected behavior is clear, add one focused test "
        "using the project's conventions and run the narrowest relevant test command. Scope "
        "edits to the test files. If expectations are unclear or the test fails, stop and "
        "report what you found.",
    ),
    (
        "Make one test deterministic",
        "Find one existing test that depends on timing, randomness, test order, the network, "
        "or machine settings. If the cause is clear, isolate that dependency using the "
        "project's existing test fixtures or mocks. Limit edits to test files and preserve "
        "the behavior being verified and the strength of the assertions. Run the targeted "
        "test repeatedly if practical and report what you verified. If you cannot confirm "
        "the cause, report your findings in this chat.",
    ),
    (
        "Audit onboarding and runbooks",
        "Do a read-only walkthrough of the project's onboarding and routine operations docs. "
        "Trace setup, configuration, local verification, and any documented troubleshooting "
        "steps to their current scripts and files. List the most important gaps in the order a "
        "new contributor would hit them, with evidence and a proposed fix for each. Mark steps "
        "you could not verify by inspection.",
    ),
    (
        "Build a maintenance backlog",
        "Review the project's structure, docs, and test coverage for concrete maintenance work. "
        "Return up to five evidence-backed tasks, ranked by benefit and effort, with file paths "
        "and one acceptance check each. Pick one small task worth tackling first. Keep this "
        "pass read-only.",
    ),
)
