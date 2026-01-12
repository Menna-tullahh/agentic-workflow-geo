from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Protocol

from app.orchestrator.state import OrchestratorState


class ModuleRunner(Protocol):
    def __call__(self, state: OrchestratorState) -> dict:
        ...


@dataclass(frozen=True)
class ModuleRegistration:
    name: str
    runner: ModuleRunner


class ModuleRegistry:
    """
    Registry of module runners to keep orchestrator decoupled from module implementations.

    A module runner can be:
      - a simple function (single-node behavior), or
      - a wrapper around a compiled LangGraph subgraph (state -> graph.invoke(state)).
    """

    def __init__(self) -> None:
        self._modules: Dict[str, ModuleRegistration] = {}

    def register(self, name: str, runner: ModuleRunner) -> None:
        self._modules[name] = ModuleRegistration(name=name, runner=runner)

    def get(self, name: str) -> ModuleRunner:
        if name not in self._modules:
            raise KeyError(f"Module not registered: {name}")
        return self._modules[name].runner

    def list_modules(self) -> list[str]:
        return sorted(self._modules.keys())
