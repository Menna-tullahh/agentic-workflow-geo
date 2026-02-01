




# def step1():
#     if is_skip_intent(llm, user_text):
#         return Step1Extract(), {}
#     obj = _llm_extract(llm, system_prompt=_step_system_prompt(1), user_text=user_text, model=Step1Extract)
#     ex = obj if isinstance(obj, Step1Extract) else _heuristic_step1(user_text)
#     patch: Dict[str, Any] = {}
#     if ex.office_name:
#         patch["office_name"] = ex.office_name
#     return ex, patch