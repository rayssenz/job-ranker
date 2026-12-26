from itertools import product
from pathlib import Path

import pytest
from support import RUBRIC, RUBRIC_TEXT, points

import jobranker
from jobranker.rubric import DEFAULT_RUBRIC, Rubric, RubricError, default_rubric, load_rubric


def rubric(**weights: int) -> Rubric:
    return Rubric.model_validate(
        {
            "criteria": [
                {"name": name, "weight": weight, "description": f"About {name}."}
                for name, weight in weights.items()
            ]
        }
    )


@pytest.mark.parametrize(
    ("role", "skills", "level", "total"),
    [
        (1, 1, 1, 0),
        (5, 5, 5, 100),
        (3, 3, 3, 50),
        (5, 3, 4, 80),
        (1, 5, 5, 50),
        (5, 1, 1, 50),
        # 12.5 and 37.5: a half is always rounded up, never to the even number.
        (2, 1, 1, 13),
        (4, 1, 1, 38),
    ],
)
def test_total_follows_the_weights(role: int, skills: int, level: int, total: int) -> None:
    assert RUBRIC.total({"role": role, "skills": skills, "level": level}) == total


def test_the_same_points_always_give_the_same_total() -> None:
    names = ("role", "skills", "level")
    every = [dict(zip(names, points, strict=True)) for points in product(range(1, 6), repeat=3)]
    first = [RUBRIC.total(points) for points in every]
    # Another object from the same file, and the points in another order.
    again = Rubric.model_validate(RUBRIC.model_dump())
    turned = [dict(reversed(points.items())) for points in every]
    assert [again.total(points) for points in turned] == first
    assert [RUBRIC.total(points) for points in every] == first
    assert all(total is not None and 0 <= total <= 100 for total in first)


def test_one_more_point_never_lowers_the_total() -> None:
    for role, skills, level in product(range(1, 5), repeat=3):
        points = {"role": role, "skills": skills, "level": level}
        before = RUBRIC.total(points)
        for name in points:
            after = RUBRIC.total(points | {name: points[name] + 1})
            assert before is not None and after is not None and after > before


def test_weights_need_not_add_up_to_a_hundred() -> None:
    points = {"role": 5, "skills": 3}
    assert rubric(role=1, skills=1).total(points) == 75
    assert rubric(role=50, skills=50).total(points) == 75


@pytest.mark.parametrize("points", [{}, {"role": 5}, {"role": 5, "skills": 5, "place": 5}])
def test_points_for_other_criteria_have_no_total(points: dict[str, int]) -> None:
    assert RUBRIC.total(points) is None


def test_digest_follows_what_the_judge_reads_and_not_the_weights() -> None:
    base = rubric(role=50, skills=50)
    assert rubric(role=10, skills=90).digest == base.digest
    assert rubric(role=50, level=50).digest != base.digest
    changed = base.model_dump()
    changed["criteria"][0]["description"] = "Something else."
    assert Rubric.model_validate(changed).digest != base.digest


def test_rubric_is_read_from_a_file(tmp_path: Path) -> None:
    path = tmp_path / "rubric.yaml"
    path.write_text(RUBRIC_TEXT)
    assert load_rubric(path) == RUBRIC
    assert RUBRIC.names == ("role", "skills", "level")


def with_dealbreakers(cap: int = 40) -> Rubric:
    fields = RUBRIC.model_dump()
    fields["dealbreaker_cap"] = cap
    for criterion in fields["criteria"]:
        criterion["dealbreaker"] = criterion["name"] in ("skills", "level")
    return Rubric.model_validate(fields)


@pytest.mark.parametrize(
    ("given", "total", "capped"),
    [
        # Without the cap: 80, 70 and 50.
        ((5, 5, 1), 40, ("level",)),
        ((5, 1, 5), 40, ("skills",)),
        ((5, 1, 1), 40, ("skills", "level")),
        # Two points are weak and no dealbreaker, and a total below the cap stays as it is.
        ((5, 5, 2), 85, ()),
        ((2, 1, 1), 13, ()),
        # The role is not marked as a dealbreaker.
        ((1, 5, 5), 50, ()),
        ((4, 4, 4), 75, ()),
    ],
)
def test_a_dealbreaker_with_the_lowest_points_caps_the_total(
    given: tuple[int, int, int], total: int, capped: tuple[str, ...]
) -> None:
    rubric = with_dealbreakers()
    assert rubric.total(points(*given)) == total
    assert rubric.capped_by(points(*given)) == capped


def test_the_cap_is_no_part_of_what_the_judge_reads() -> None:
    assert with_dealbreakers().digest == RUBRIC.digest
    assert with_dealbreakers(cap=20).total(points(5, 5, 1)) == 20
    assert RUBRIC.capped_by(points(5, 5, 1)) == ()
    assert with_dealbreakers().capped_by({"role": 1}) == ()


GOOD = "{name: role, weight: 1, description: x}"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "criteria: []",
        "criteria: [{name: role}]",
        "criteria: [{name: role, weight: 0, description: x}]",
        "criteria: [{name: role, weight: 1.5, description: x}]",
        "criteria: [{name: role, weight: true, description: x}]",
        "criteria: [{name: role, weight: 1, description: ''}]",
        "criteria: [{name: 'Role one', weight: 1, description: x}]",
        f"criteria: [{GOOD}, {GOOD}]",
        f"criteria: [{GOOD}]\nextra: 1",
        f"criteria: [{GOOD}]\ndealbreaker_cap: 101",
        "criteria: [{name: role, weight: 1, description: x, dealbreaker: 3}]",
        "criteria: [",
    ],
)
def test_a_file_that_is_no_rubric_is_refused_by_name(tmp_path: Path, text: str) -> None:
    path = tmp_path / "rubric.yaml"
    path.write_text(text)
    with pytest.raises(RubricError, match="rubric.yaml"):
        load_rubric(path)


def test_a_missing_rubric_is_named(tmp_path: Path) -> None:
    with pytest.raises(RubricError, match="not found"):
        load_rubric(tmp_path / "rubric.yaml")


def test_the_order_of_the_criteria_is_no_change() -> None:
    turned = Rubric(criteria=RUBRIC.criteria[::-1])
    assert turned.digest == RUBRIC.digest
    assert turned.total(points(5, 3, 4)) == RUBRIC.total(points(5, 3, 4)) == 80


def test_own_rubric_wins_and_the_one_of_the_package_is_used_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert default_rubric() == DEFAULT_RUBRIC
    own = tmp_path / "config" / "rubric.yaml"
    own.parent.mkdir()
    own.write_text(RUBRIC_TEXT)
    assert load_rubric(default_rubric()) == RUBRIC


def test_the_rubric_lies_inside_the_package_and_can_be_used() -> None:
    assert DEFAULT_RUBRIC.parent == Path(jobranker.__file__).parent
    loaded = load_rubric(DEFAULT_RUBRIC)
    assert loaded.total(dict.fromkeys(loaded.names, 5)) == 100
    assert loaded.total(dict.fromkeys(loaded.names, 1)) == 0
