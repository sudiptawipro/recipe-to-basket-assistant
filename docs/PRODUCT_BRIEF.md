# Product brief

## One-line description

An AI-powered recipe-to-basket assistant that turns a dish idea or recipe webpage into a shopping basket in a quick-commerce app chosen by the user.

## Problem

People often know what they want to cook but still need to interpret a recipe, calculate ingredients, work out what is missing at home, search for suitable grocery products and manually add those products to a retailer cart. This creates repetitive work across recipe websites and shopping apps.

## Product promise

**From a dish you want to cook to a basket ready for your review.**

The assistant handles the translation from cooking intent to shopping intent. It does not take control away from the user: the user selects the retailer, reviews product choices, confirms cart changes and separately approves any order.

## Target user and jobs to be done

A busy home cook who:
- has a dish in mind but does not yet have a structured ingredient list;
- finds recipes on websites and wants a fast way to turn them into a shopping list;
- wants to avoid buying ingredients already in the pantry;
- shops using quick-commerce services and wants the basket prepared without manually searching item by item;
- wants to remain in control of product choices and checkout.

## Entry points

1. **Dish-first (primary):** “I want to make chicken Thai green curry for four.” The assistant creates or retrieves a recipe and builds the ingredient plan.
2. **Recipe-first (secondary):** The user pastes a recipe URL or invokes the Chrome extension on a recipe page. The assistant extracts the recipe and starts from its ingredients.

Both entry points converge into the same workflow after a structured recipe is available.

## Core user journey

1. User describes a dish or provides a recipe URL.
2. Assistant extracts or generates a recipe and confirms servings.
3. Assistant normalises ingredients, amounts and units; user reviews the list.
4. Assistant checks the user's pantry and identifies missing quantities.
5. User chooses Swiggy Instamart or Zepto and confirms delivery location/serviceability.
6. Assistant searches the selected retailer's catalogue and maps ingredients to available products.
7. User reviews exact products and quantities; after confirmation, the assistant adds them to the retailer cart and verifies the cart.
8. Assistant shows the final cart, delivery details and payable amount. User explicitly approves checkout.
9. If permitted by the retailer integration, the assistant submits the order and displays confirmation/tracking.

## MVP scope

- Chrome extension side panel with dish prompt and recipe URL input.
- Recipe extraction from structured page data (schema.org Recipe JSON-LD) with DOM and LLM fallback.
- Dish-to-recipe generation with structured output.
- Serving-size scaling and ingredient normalisation.
- Basic user-managed pantry.
- PostgreSQL persistence for user data and workflow state.
- One retailer selected per shopping session.
- Swiggy Instamart integration prototype first; Zepto adapter after access/auth feasibility is validated.
- Product matching with confidence and user resolution for ambiguous matches.
- Cart update and cart read-back verification through authorised retailer tools.
- Explicit approval gate before cart mutation and separate explicit approval before checkout.
- Mock retailer adapters and comprehensive tests before live integration.

## Out of scope for the first version

- Cross-retailer or per-item price comparison.
- Automatically choosing between Swiggy and Zepto based on price.
- Retailer site scraping or private/unofficial APIs.
- Browser automation to control logged-in retailer pages.
- Storing retailer passwords, OTPs or payment credentials.
- Autonomous order placement without user approval.
- Nutrition/medical advice, meal planning calendars, social recipe sharing, restaurant ordering, or multi-agent collaboration.

## Product success criteria

- A user can provide a dish idea and receive a valid, editable structured recipe.
- Ingredient quantities scale correctly for the selected servings.
- Pantry items are deducted transparently, without silently discarding uncertain matches.
- Every product added to the retailer cart is linked to a required ingredient and visible to the user.
- The assistant verifies the actual retailer cart after cart updates.
- No checkout action can occur without fresh explicit user approval for the final cart and amount.
- A user can complete the workflow with mocked retailer tools even before live retailer access is approved.
