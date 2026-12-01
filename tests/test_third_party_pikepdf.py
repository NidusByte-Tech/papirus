from pavrelio import third_party


def test_qpdf_library_names_are_licensed_on_every_platform():
    names = [
        "qpdf30-14efc7eef6c9cae2095b94960308fa11.dll",  # Windows (delvewheel)
        "libqpdf.30.dylib",  # macOS (delocate)
        "libqpdf-3f2a1b.so.30.1.0",  # Linux (auditwheel)
    ]
    components, unknown = third_party.native_library_components(names)
    assert unknown == []
    assert [component.name for component in components] == ["QPDF"]
    assert components[0].license == "Apache-2.0"


def test_pikepdf_passes_the_strict_gate_without_gpl_texts():
    inventory = third_party.build_inventory(["libtesseract-5.dll"], strict=True)
    pikepdf = next(c for c in inventory["components"] if c["name"].lower() == "pikepdf")
    titles = {text["title"] for text in pikepdf["texts"]}
    assert pikepdf["license"] == "MPL-2.0"
    assert "qpdf.txt" in titles
    assert not titles & {"GPL-3.0.txt", "GCC-exception-3.1.txt"}
