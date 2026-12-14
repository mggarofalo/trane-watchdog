"""The watchdog must never reference a nexia method that changes the house."""

import ast
import inspect
import re
from pathlib import Path

from nexia.automation import NexiaAutomation
from nexia.home import NexiaHome
from nexia.thermostat import NexiaThermostat
from nexia.zone import NexiaThermostatZone

PACKAGE = Path(__file__).resolve().parents[1] / "trane_watchdog"
SETTER = re.compile(r"^(set_|call_|select_|activate$)")


def setter_names() -> set[str]:
    names = set()
    for cls in (NexiaHome, NexiaThermostat, NexiaThermostatZone, NexiaAutomation):
        for name, member in inspect.getmembers(cls):
            if SETTER.match(name) and inspect.iscoroutinefunction(member):
                names.add(name)
    return names


def referenced_names(source: str) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.alias):
            names.add(node.name.rsplit(".", 1)[-1])
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.add(node.value)  # getattr(zone, "set_mode")
    return names


def test_setters_are_known():
    # If the library renames its setters, this test must be revisited.
    assert {
        "set_heat_cool_temp",
        "set_mode",
        "set_fan_mode",
        "call_permanent_hold",
        "call_return_to_schedule",
        "activate",
    } <= setter_names()


def test_package_references_no_setter():
    setters = setter_names()
    offenders = {
        f"{path.name}: {name}"
        for path in PACKAGE.glob("*.py")
        for name in referenced_names(path.read_text()) & setters
    }
    assert not offenders, f"read-only watchdog references thermostat setters: {sorted(offenders)}"


def test_detector_catches_a_setter():
    assert "set_heat_cool_temp" in referenced_names("await zone.set_heat_cool_temp(70, 75)")
    assert "set_mode" in referenced_names("getattr(zone, 'set_mode')")


NEXIA_HELPERS = {"post_url", "put_url", "_get_url", "_api_key_headers"}


def imported_modules(source: str) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    return modules


def test_nexia_and_its_request_helpers_only_in_the_trane_client():
    offenders = {
        f"{path.name}: {name}"
        for path in PACKAGE.glob("*.py")
        if path.name != "trane_client.py"
        for name in (referenced_names(path.read_text()) & NEXIA_HELPERS)
        | (imported_modules(path.read_text()) & {"nexia"})
    }
    assert not offenders, f"only trane_client.py may touch nexia: {sorted(offenders)}"


def test_trane_client_never_uses_the_signing_in_helpers():
    # They sign in again after a 302; schedule requests must not.
    names = referenced_names((PACKAGE / "trane_client.py").read_text())
    assert not names & {"post_url", "put_url", "_get_url"}
