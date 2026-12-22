from decimal import Decimal

from recipe_to_basket.domain.products import ProductCandidate, Retailer, rank_product_candidates


def candidate(
    name: str, quantity: int, unit: str, price: str, available: bool = True
) -> ProductCandidate:
    return ProductCandidate(
        retailer=Retailer.SWIGGY_INSTAMART,
        retailer_product_id=name,
        ingredient_name="chicken breast",
        display_name=name,
        pack_quantity=Decimal(quantity),
        pack_unit=unit,
        available=available,
        confidence=Decimal("0.9"),
        reason="fixture",
        unit_price=Decimal(price),
    )


def test_rank_candidates_prefers_relevant_available_pack_fit_and_cost() -> None:
    ranked = rank_product_candidates(
        [
            candidate("Chicken Nuggets 1 kg", 1000, "g", "80"),
            candidate("Chicken Breast 500 g", 500, "g", "110"),
            candidate("Chicken Breast 500 g out of stock", 500, "g", "60", available=False),
            candidate("Chicken Breast Value 500 g", 500, "g", "95"),
        ],
        "chicken breast",
        Decimal(400),
        "g",
    )

    # Nuggets do not match "chicken breast", so they are dropped rather than offered.
    assert [item.display_name for item in ranked] == [
        "Chicken Breast Value 500 g",
        "Chicken Breast 500 g",
        "Chicken Breast 500 g out of stock",
    ]
    assert ranked[0].confidence == Decimal("1.00")
    assert ranked[0].recommended_quantity == 1
    assert ranked[0].estimated_total == Decimal(95)


def test_rank_candidates_returns_at_most_five_variants() -> None:
    choices = [
        candidate(f"Chicken Breast option {index} 500 g", 500, "g", str(index + 1))
        for index in range(8)
    ]
    assert len(rank_product_candidates(choices, "chicken breast", Decimal(400), "g")) == 5
