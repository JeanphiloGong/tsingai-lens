import pytest

from research.analysis_selection.application import property_matching


@pytest.mark.parametrize(
    ("source_label", "canonical_label"),
    (
        ("UTS [MPa]", "ultimate tensile strength"),
        ("TE (%)", "total elongation"),
        ("\u03c3y (MPa)", "yield strength"),
        ("Icorr (A/cm2)", "corrosion current density"),
        ("Max. defect diameter (LCSM)", "max defect diameter"),
    ),
)
def test_normalize_property_label_preserves_source_alias_behavior(
    source_label: str,
    canonical_label: str,
) -> None:
    assert (
        property_matching.normalize_property_label(source_label) == canonical_label
    )


def test_elongation_percentage_objective_matches_source_el_percent_alias() -> None:
    assert (
        property_matching.normalize_property_label("elongation percentage")
        == "elongation"
    )
    assert property_matching.source_text_mentions_axis(
        "Preheating increased the El% by approximately 14%.",
        "elongation percentage",
    )


def test_broad_objective_matches_specific_measurement() -> None:
    assert property_matching.property_matches_target_axes(
        "mechanical properties",
        target_axes=("yield strength",),
    )
    assert property_matching.source_text_mentions_axis(
        "The measured relative density was 99.2%.",
        "densification",
    )


def test_umbrella_outcome_keeps_source_specific_measurement_in_scope() -> None:
    assert property_matching.outcome_matches_objective_scope(
        "fatigue life",
        ("fatigue behaviour",),
    )
    assert not property_matching.outcome_matches_objective_scope(
        "corrosion current density",
        ("fatigue behaviour",),
    )


@pytest.mark.parametrize(
    ("source_label", "objective_outcomes"),
    (
        ("cellular-dendritic microstructure", ("microstructure",)),
        ("relative density", ("densification",)),
        ("max defect length", ("defect structure",)),
    ),
)
def test_broad_outcome_scope_matches_expanded_source_measurements(
    source_label: str,
    objective_outcomes: tuple[str, ...],
) -> None:
    assert property_matching.outcome_matches_objective_scope(
        source_label,
        objective_outcomes,
    )


def test_relative_density_test_context_accepts_source_named_density_with_normalization() -> None:
    context = (
        {
            "name": "density measurement method",
            "value": "Archimedes method",
            "applies_to_outcomes": ["sample density"],
        },
        {
            "name": "normalization density",
            "value": 4.43,
            "unit": "g/cm3",
            "applies_to_outcomes": ["sample density"],
        },
    )

    applicable = property_matching.applicable_test_context_attributes(
        context,
        "relative density",
        reference_attributes=(
            {
                "name": "nominal Ti-6Al-4V density",
                "value": 4.43,
                "unit": "g/cm3",
                "context_scope": "background",
            },
        ),
    )

    assert applicable == context


def test_relative_density_requires_numeric_reference_density_relation() -> None:
    method = {
        "name": "sample density measurement method",
        "value": "Archimedes method",
        "applies_to_outcomes": ["sample density"],
    }

    assert property_matching.applicable_test_context_attributes(
        (method,),
        "relative density",
        reference_attributes=(
            {
                "name": "density",
                "value": 4.43,
            },
        ),
    ) == ()
    assert property_matching.applicable_test_context_attributes(
        (method,),
        "relative density",
        reference_attributes=(
            {
                "name": "nominal Ti-6Al-4V density",
                "value": "not reported",
            },
        ),
    ) == ()


def test_relative_density_test_context_does_not_accept_unrelated_density_or_method() -> None:
    assert not property_matching.applicable_test_context_attributes(
        (
            {
                "name": "porosity measurement method",
                "value": "X-ray CT",
                "applies_to_outcomes": ["porosity"],
            },
        ),
        "relative density",
    )
    assert not property_matching.applicable_test_context_attributes(
        (
            {
                "name": "density measurement method",
                "value": "Archimedes method",
                "applies_to_outcomes": ["sample density"],
            },
        ),
        "relative density",
    )


def test_unscoped_test_context_keeps_one_method_with_its_conditions() -> None:
    context = (
        {"name": "test method", "value": "tensile test"},
        {"name": "test temperature", "value": 25, "unit": "C"},
    )

    assert property_matching.applicable_test_context_attributes(
        context,
        "elongation",
    ) == context


def test_unscoped_test_context_ignores_narrative_metadata() -> None:
    method = {"name": "method", "value": "X-ray computed tomography"}
    context = (
        method,
        {"name": "details", "value": "Paper-specific summary."},
        {"name": "methods", "value": "Paper-specific methods narrative."},
    )

    assert property_matching.applicable_test_context_attributes(
        context,
        "porosity",
    ) == (method,)


def test_unscoped_test_context_rejects_multiple_unassigned_methods() -> None:
    assert property_matching.applicable_test_context_attributes(
        (
            {"name": "method", "value": "X-ray computed tomography"},
            {"name": "measurement method", "value": "Archimedes method"},
        ),
        "relative density",
    ) == ()


@pytest.mark.parametrize(
    ("outcome", "requires_resolution"),
    (
        ("microstructure", True),
        ("defect structure", True),
        ("corrosion resistance", True),
        ("grain morphology", False),
        ("fatigue strength", False),
        ("relative density", False),
    ),
)
def test_only_multi_measurement_outcome_families_require_resolution(
    outcome: str,
    requires_resolution: bool,
) -> None:
    assert (
        property_matching.outcome_label_requires_resolution(outcome)
        is requires_resolution
    )


@pytest.mark.parametrize(
    "outcome",
    ("anisotropic mechanical properties", "microstructural anisotropy"),
)
def test_modified_broad_outcome_families_require_resolution(outcome: str) -> None:
    assert property_matching.outcome_label_requires_resolution(outcome)


def test_density_match_ignores_energy_density_phrase() -> None:
    assert not property_matching.source_text_mentions_axis(
        "The volumetric energy density was 80 J/mm3.",
        "density",
    )


def test_process_symbol_hints_preserve_current_context_mapping() -> None:
    assert property_matching.process_column_axis_keys("\u03b8") == {
        "scan strategy rotation angle"
    }
    assert property_matching.process_column_axis_keys("\u03b1") == {
        "build orientation alpha angle"
    }


def test_specific_process_axes_match_broad_objective_scopes() -> None:
    assert property_matching.process_axis_matches_objective_scope(
        "scan strategy rotation angle",
        "scanning strategy",
    )
    assert property_matching.process_axis_matches_objective_scope(
        "build orientation alpha angle",
        "build orientation",
    )
    assert not property_matching.process_axis_matches_objective_scope(
        "laser power",
        "build orientation",
    )


def test_source_text_mentions_specific_process_axis_alias() -> None:
    """A source's broad process label remains discoverable for a specific axis."""

    assert property_matching.source_text_mentions_objective_variable(
        "Yield strength was compared across scanning strategy A, B, and C.",
        "scan strategy rotation angle",
    )


def test_axis_matching_preserves_explicit_synonyms_and_source_aliases() -> None:
    assert property_matching.axis_values_match(
        "scan strategy",
        "scanning strategy",
    )
    assert property_matching.axis_values_match(
        "preheating",
        "base plate preheating temperature",
    )
    assert property_matching.axis_values_match(
        "cracking",
        "crack formation",
    )
    assert property_matching.source_text_mentions_axis("E p", "pitting potential")


def test_axis_values_match_accepts_dropped_e_gerund_variant() -> None:
    assert property_matching.axis_values_match("trace distance", "tracing distance")


def test_variable_theme_membership_does_not_create_axis_equivalence() -> None:
    assert property_matching.shared_variable_theme(
        (
            ("annealing temperature",),
            ("solution temperature", "aging temperature"),
            ("HIP temperature",),
        )
    ) == "thermal post-processing condition"
    assert property_matching.variable_matches_objective_scope(
        "annealing temperature",
        "thermal post-processing condition",
    )
    assert property_matching.variable_matches_objective_scope(
        "HIP temperature",
        "thermal post-processing condition",
    )
    assert property_matching.variable_matches_objective_scope(
        "Solubility temperatures ° C",
        "thermal post-processing condition",
    )
    assert not property_matching.axis_values_match(
        "annealing temperature",
        "HIP temperature",
    )
    assert (
        property_matching.resolve_objective_axis(
            "annealing temperature",
            ("thermal post-processing condition",),
        )
        is None
    )


def test_energy_input_scope_covers_precise_laser_interventions_without_equating_them() -> None:
    assert property_matching.variable_matches_objective_scope(
        "laser power",
        "energy input",
    )
    assert property_matching.variable_matches_objective_scope(
        "scan speed",
        "energy input",
    )
    assert property_matching.variable_matches_objective_scope(
        "volumetric energy density",
        "energy input (laser power, scan speed, energy density)",
    )
    assert not property_matching.axis_values_match("laser power", "scan speed")
    assert (
        property_matching.resolve_objective_axis(
            "laser power",
            ("energy input (laser power, scan speed, energy density)",),
        )
        is None
    )


def test_source_text_matches_normalized_objective_outcome_alias() -> None:
    assert property_matching.source_text_mentions_axis(
        "Increasing laser power enhanced elongation from 15.4% to 20.1%.",
        "ductility",
    )


def test_fatigue_strength_measurement_variant_matches_qualified_objective() -> None:
    """A cycle-qualified Objective must recognize an explicit fatigue metric."""

    assert property_matching.property_matches_target_axes(
        "FAT at 10 4 cycles [MPa]",
        target_axes=("high cycle fatigue strength",),
    )
    assert not property_matching.property_matches_target_axes(
        "low cycle fatigue strength",
        target_axes=("high cycle fatigue strength",),
    )


def test_source_defined_outcome_alias_requires_an_explicit_definition() -> None:
    objective = type(
        "Objective",
        (),
        {"outcomes": ("densification index",)},
    )()
    assert property_matching.normalize_source_defined_objective_property(
        "DIDX",
        source_text="Table 3. DIDX means densification index. DIDX = 99.1%.",
        objective_context=objective,
    ) == "densification index"
    assert property_matching.normalize_source_defined_objective_property(
        "DIDX",
        source_text="Table 3. DIDX = 99.1%.",
        objective_context=objective,
    ) == "didx"


@pytest.mark.parametrize(
    "source_text",
    (
        "Input current (induction heater), I",
        "The inductive energy was increased during deposition.",
        "The induction heating input current was 200 A.",
    ),
)
def test_energy_input_scope_covers_induction_heating_energy(source_text: str) -> None:
    assert property_matching.source_text_mentions_objective_variable(
        source_text,
        "energy input",
    )


def test_build_preheating_is_outside_the_thermal_post_processing_theme() -> None:
    assert not property_matching.variable_matches_objective_scope(
        "base plate preheating temperature",
        "thermal post-processing condition",
    )
    assert property_matching.variable_matches_objective_scope(
        "base plate preheating temperature",
        "build preheating condition",
    )
    assert property_matching.source_text_mentions_objective_variable(
        "The annealing temperature was increased to 850 C.",
        "thermal post-processing condition",
    )


@pytest.mark.parametrize(
    ("source_label", "objective_axes", "expected"),
    (
        ("Laser power (W)", ("laser power",), "laser power"),
        (
            "preheating",
            ("base plate preheating temperature",),
            "base plate preheating temperature",
        ),
        ("density", ("density", "relative density"), "density"),
        ("unmapped condition", ("laser power",), None),
    ),
)
def test_resolve_objective_axis_requires_one_unambiguous_match(
    source_label: str,
    objective_axes: tuple[str, ...],
    expected: str | None,
) -> None:
    assert (
        property_matching.resolve_objective_axis(source_label, objective_axes)
        == expected
    )


def test_generic_model_roles_do_not_replace_specific_source_labels() -> None:
    assert not property_matching.process_role_is_specific("parameter variable")
    assert property_matching.process_role_is_specific("laser power")
    assert not property_matching.result_role_is_specific_property("predicted result")
    assert property_matching.result_role_is_specific_property("yield strength")


def test_material_scope_matching_distinguishes_alias_broad_and_conflicting_labels() -> None:
    assert property_matching.material_values_match_for_scope(
        "TiAl6V4 alloy",
        "Ti-6Al-4V",
    )
    assert property_matching.material_values_match_for_scope(
        "titanium alloy",
        "Ti-6Al-4V",
    )
    assert property_matching.material_match_quality(
        "titanium alloy",
        "Ti-6Al-4V",
    ).value == "possible"
    assert property_matching.material_match_quality(
        "metal additively manufactured material",
        "Ti-6Al-4V",
    ).value == "unknown"
    assert not property_matching.material_values_match_for_scope(
        "Al7075",
        "Ti-6Al-4V",
    )
    assert property_matching.material_value_matches_objective_comparison_scope(
        "TiAl6V4 alloy",
        "Ti-6Al-4V",
    )
    assert property_matching.material_value_matches_objective_comparison_scope(
        "stainless steel 316L",
        "316L stainless steel",
    )
    assert not property_matching.material_value_matches_objective_comparison_scope(
        "titanium alloy",
        "Ti-6Al-4V",
    )
    assert not property_matching.material_value_matches_objective_comparison_scope(
        "17-4PH stainless steel",
        "Ti-6Al-4V",
    )


def test_material_scope_does_not_equate_unregistered_material_families() -> None:
    """A shared word such as nickel is not proof of material identity."""

    assert not property_matching.material_values_match_for_scope(
        "nickel foam",
        "nickel alloy",
    )
    assert not property_matching.material_values_match_for_scope(
        "polyimide film",
        "polyimide composite",
    )
    assert not property_matching.material_values_match_for_scope(
        "catalyst A",
        "catalyst B",
    )


def test_material_match_quality_preserves_unknown_as_reviewable() -> None:
    quality = property_matching.material_match_quality(
        "nickel foam",
        "nickel alloy",
    )

    assert quality.value == "unknown"
    assert property_matching.material_match_quality(
        "unknown",
        "unknown",
    ).value == "unknown"
    assert property_matching.material_match_quality(
        "titanium alloy",
        "titanium alloy",
    ).value == "possible"
    assert not property_matching.material_value_matches_objective_comparison_scope(
        "titanium alloy",
        "titanium alloy",
    )
    assert property_matching.material_match_quality(
        "聚酰亚胺薄膜",
        "聚酰亚胺薄膜",
    ).value == "unknown"
    assert not property_matching.material_value_matches_objective_comparison_scope(
        "聚酰亚胺薄膜",
        "聚酰亚胺薄膜",
    )
    assert property_matching.material_registry_version()


def test_material_text_mentions_requires_a_complete_registered_alias() -> None:
    assert property_matching.source_text_mentions_material(
        "Ti6Al4V samples were evaluated after annealing.",
        "Ti-6Al-4V",
    )
    assert not property_matching.source_text_mentions_material(
        "The static C4 model was evaluated after annealing.",
        "TC4",
    )
    assert not property_matching.source_text_mentions_material(
        "The investigated grade was 316LN.",
        "316L stainless steel",
    )


@pytest.mark.parametrize("value", ("N/A", "not available", "未报告", "未知"))
def test_material_registry_preserves_declared_missing_values(value: str) -> None:
    assert property_matching.material_identity_key(value) is None


@pytest.mark.parametrize(
    ("unregistered_form", "registered_material"),
    (
        ("17.4 pH", "17-4PH stainless steel"),
        ("316/L", "316L stainless steel"),
        ("T/C4", "Ti-6Al-4V"),
    ),
)
def test_material_registry_does_not_create_aliases_by_dropping_punctuation(
    unregistered_form: str,
    registered_material: str,
) -> None:
    assert property_matching.material_match_quality(
        unregistered_form,
        registered_material,
    ).value == "unknown"
