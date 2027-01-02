"""Small compatibility helpers for Streamlit widgets across supported versions."""

import inspect


def stretch_width_kwargs(widget) -> dict[str, object]:
    """Use the current width API, falling back only for older Streamlit versions."""
    try:
        parameters = inspect.signature(widget).parameters
    except (TypeError, ValueError):
        parameters = {}
    if "width" in parameters:
        return {"width": "stretch"}
    return {"use_container_width": True}
