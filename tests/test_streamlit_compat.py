from banxi.streamlit_compat import stretch_width_kwargs


def modern_widget(*, width="stretch"):
    return width


def older_widget(*, use_container_width=None):
    return use_container_width


def test_uses_stretch_for_current_streamlit_and_fallback_for_older_signature():
    assert stretch_width_kwargs(modern_widget) == {"width": "stretch"}
    assert stretch_width_kwargs(older_widget) == {"use_container_width": True}
