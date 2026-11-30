"""World engine: the main-timeline model, one isolated model per role, and an arbiter, deciding the next state.

contract (what a role field holds) → plan (plain data per role) → prompts (text) → parse → apply (plain data).
"""
