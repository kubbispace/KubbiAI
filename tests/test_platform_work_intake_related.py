from kubbiai.platform.work.application.intake import distinct_resources


def test_triage_suggests_each_knowledge_resource_once():
    hits = [
        {"resource_id": 7, "section_path": "Harness › Desenvolvimento", "score": 0.9},
        {"resource_id": 7, "section_path": "Harness › Checklist", "score": 0.8},
        {"resource_id": 3, "section_path": "Funções de leitura", "score": 0.7},
        {"resource_id": 7, "section_path": "Harness › Deploy", "score": 0.6},
    ]
    # Several sections of one document are one suggestion, keeping the best-ranked section.
    assert [(h["resource_id"], h["section_path"]) for h in distinct_resources(hits)] == [
        (7, "Harness › Desenvolvimento"),
        (3, "Funções de leitura"),
    ]
