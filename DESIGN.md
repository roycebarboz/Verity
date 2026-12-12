---
name: Verity
description: A calm, exact, businesslike support chat for CloudOps Customers.
colors:
  ink-navy: "#131b2e"
  ink-black: "#000000"
  signal-blue: "#0058be"
  cool-paper: "#f7f9fb"
  white-sheet: "#ffffff"
  nav-grey: "#e0e3e5"
  hairline: "#c6c6cd"
  control-edge: "#76777d"
  body-ink: "#191c1e"
  muted-ink: "#45464d"
  on-ink: "#ffffff"
  error-red: "#ba1a1a"
  error-wash: "#ffdad6"
  error-ink: "#93000a"
typography:
  display:
    fontFamily: "Inter, sans-serif"
    fontSize: "30px"
    fontWeight: 700
    lineHeight: "38px"
    letterSpacing: "-0.02em"
  headline:
    fontFamily: "Inter, sans-serif"
    fontSize: "24px"
    fontWeight: 600
    lineHeight: "32px"
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Inter, sans-serif"
    fontSize: "18px"
    fontWeight: 600
    lineHeight: "26px"
  body:
    fontFamily: "Inter, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: "20px"
  body-sm:
    fontFamily: "Inter, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "18px"
  label:
    fontFamily: "Inter, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: "16px"
    letterSpacing: "0.05em"
  code:
    fontFamily: "JetBrains Mono, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "18px"
rounded:
  sm: "2px"
  md: "4px"
  lg: "8px"
spacing:
  stack-sm: "8px"
  stack-md: "16px"
  stack-lg: "24px"
  gutter: "24px"
  margin-page: "32px"
components:
  button-primary:
    backgroundColor: "{colors.ink-navy}"
    textColor: "{colors.on-ink}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-nav:
    textColor: "{colors.body-ink}"
    typography: "{typography.label}"
  button-nav-hover:
    textColor: "{colors.signal-blue}"
  input-text:
    backgroundColor: "{colors.white-sheet}"
    textColor: "{colors.body-ink}"
    rounded: "{rounded.md}"
    padding: "8px 12px"
  bubble-customer:
    backgroundColor: "{colors.ink-navy}"
    textColor: "{colors.on-ink}"
    rounded: "{rounded.lg}"
    padding: "8px 16px"
  bubble-verity:
    backgroundColor: "{colors.white-sheet}"
    textColor: "{colors.body-ink}"
    rounded: "{rounded.lg}"
    padding: "8px 16px"
  notice-error:
    backgroundColor: "{colors.error-wash}"
    textColor: "{colors.error-ink}"
    rounded: "{rounded.md}"
    padding: "12px"
---

# Design System: Verity

## Overview

**Creative North Star: "The Careful Clerk"**

Verity looks like the person at the records desk: precise, quietly authoritative, never in a hurry to impress. The interface is a cool pale page with a single column of conversation on it, dark navy for the Customer's own words, white sheets for Verity's answers, and hairline rules in between. Nothing performs. The calm is the point: a Customer asking about a Refund should feel that every answer was checked before it was handed over.

The system is calm, exact and businesslike. It rejects the playful-chatbot register: no mascots, no gradient or glowing "AI" treatments, no bubbly avatars, no emoji, no animated flourishes. Density is moderate and the screen is mostly empty space around one 672px reading column. Color is nearly monochrome; the one blue is held back for interaction.

**Key Characteristics:**
- One centered conversation column, nothing competing with it.
- Flat and tonal: depth comes from 1px hairlines and surface tone, never shadows.
- Small, plain radii; solid fills; controls look like what they do.
- Near-black navy carries identity and action; blue is rare.
- Single typeface (Inter) with a mono companion held in reserve.

## Colors

A near-monochrome cool palette: a navy ink on pale blue-grey paper, with one reserved interactive blue and a red used only for errors.

### Primary
- **Ink Navy** (#131b2e): Primary action fill (Send, New conversation) and the Customer's message bubble. The identity color of the product.
- **Ink Black** (#000000): The "Verity" wordmark only.

### Secondary
- **Signal Blue** (#0058be): The rare interactive accent. Currently only the hover color of the top-bar text buttons. Its rarity is the point.

### Neutral
- **Cool Paper** (#f7f9fb): Page background and the sign-in backdrop.
- **White Sheet** (#ffffff): Verity's message bubbles and the sign-in card.
- **Nav Grey** (#e0e3e5): The top bar background.
- **Hairline** (#c6c6cd): Decorative borders: top bar, bubbles, composer divider, sign-in card.
- **Control Edge** (#76777d): The border of input fields, about 4.5:1 on white so the field's boundary meets WCAG non-text contrast.
- **Body Ink** (#191c1e): Default text.
- **Muted Ink** (#45464d): Empty-state prompt, closed-Conversation message, helper text.
- **On Ink** (#ffffff): Text on Ink Navy.

### Error
- **Error Red** (#ba1a1a): Inline error text.
- **Error Wash** (#ffdad6) with **Error Ink** (#93000a): The session-expired notice on the sign-in card.

### Named Rules
**The One Blue Rule.** Signal Blue appears only to say "this responds to you". It never fills a surface and never decorates.

**The Navy Means Mine Rule.** Ink Navy fill marks the Customer's own words and the Customer's own actions. Verity never speaks in navy.

## Typography

**Display / Body Font:** Inter (with sans-serif fallback)
**Mono Font:** JetBrains Mono (declared in the Tailwind config, reserved for identifiers, amounts and code; not loaded until the UI uses it)

**Character:** One sans-serif doing everything, differentiated by weight and size alone. Clean and neutral; it reads as documentation rather than as marketing.

### Hierarchy
- **Display** (700, 30px, 38px line-height, -0.02em): Defined but not currently used.
- **Headline** (600 to 700, 24px, 32px, -0.01em): The "Verity" wordmark in the top bar and on the sign-in card.
- **Title** (600, 18px, 26px): Defined for section headings; not currently used.
- **Body** (400, 14px, 20px): Defined as the intended body size. Message text currently inherits the browser default (16px) because no size class is applied.
- **Body Small** (400, 13px, 18px): Sign-in helper text, notices and inline errors.
- **Label** (600, 12px, 16px, 0.05em): Top-bar buttons "New conversation" and "Sign out".

### Named Rules
**The One Family Rule.** Hierarchy comes from weight and size, never from a second typeface. Mono is reserved for literal values (IDs, amounts, code).

## Layout

A single centered column. The conversation scrolls inside a 672px (max-w-2xl) container with 24px page gutters; the composer shares that width, pinned below the scroll area by a hairline. The app fills the viewport height (top bar 64px, scroll area, composer). Messages stack with a 16px gap. Customer messages align right and Verity's align left, each capped at 80% of the column. The sign-in view is a 384px card centered on the page with 32px internal padding and 16px between fields.

The spacing scale is 8, 16, 24 and 32px (`stack-sm`, `stack-md`, `stack-lg`/`gutter`, `margin-page`). There is no breakpoint logic: the column simply narrows with the viewport.

## Elevation & Depth

Flat and tonal. There are no shadows anywhere. Depth is expressed by three steps of surface tone (Nav Grey bar, Cool Paper page, White Sheet content) and by 1px Hairline borders. Nothing floats; there are no overlays, menus or modals.

### Named Rules
**The Hairline Rule.** Separation is a 1px Hairline or a tonal step, never a shadow, glow or blur.

## Shapes

Small, plain, rectilinear. Controls (buttons, inputs, notices) use a 4px radius; message bubbles and the sign-in card use 8px. Every container is bordered with a 1px Hairline, except Ink Navy bubbles and buttons, which are solid fills. There are no pills, circles or asymmetric corners.

## Components

Plain and dependable: controls look like what they do, with no ornament.

### Buttons
- **Shape:** Gently squared (4px radius).
- **Primary** (Send, Sign in, New conversation after a closed Conversation): Ink Navy fill, white text, semibold, 8px 16px padding. Disabled state is 50% opacity.
- **Top-bar text buttons:** Label type with no fill or border; text turns Signal Blue on hover.
- **Focus:** A global 2px Signal Blue focus ring with 2px offset applies to every control.

### Inputs / Fields
- **Style:** White fill, 1px Control Edge border, 4px radius, 8px 12px padding. The composer uses a placeholder ("Type your question") plus an aria-label; sign-in fields carry visible labels. Placeholder text is Muted Ink.
- **Focus:** The global Signal Blue focus ring. Fields have visible labels on sign-in and an accessible name on the composer.
- **Error:** Errors appear as red Body Small text beneath the fields, not on the field itself.

### Message Bubbles (signature component)
- **Customer:** Ink Navy fill, white text, 8px radius, right-aligned, max 80% width, text wraps with preserved line breaks.
- **Verity:** White Sheet fill, 1px Hairline border, 8px radius, left-aligned, same cap and wrapping. While a reply is streaming and still empty, the bubble shows an ellipsis ("…").

### Navigation
A 64px top bar in Nav Grey with a Hairline bottom border. The wordmark sits left; "New conversation" and "Sign out" sit right as Label-size text buttons with a 16px gap.

### Closed-Conversation Footer
When an Escalation closes the Conversation, the composer is replaced by a centered Muted Ink message and a primary "New conversation" button, under the same top Hairline.

## Do's and Don'ts

### Do:
- **Do** keep the conversation in one centered column no wider than 672px.
- **Do** use Ink Navy for the Customer's words and primary actions, and keep Verity's replies on White Sheet with a Hairline.
- **Do** separate surfaces with a 1px Hairline (#c6c6cd) or a tonal step.
- **Do** keep radii at 4px for controls and 8px for bubbles and cards.
- **Do** use the product's domain terms in copy: Conversation, Customer, Escalation, Refund.
- **Do** meet WCAG 2.1 AA, including a visible focus indicator on every interactive control.

### Don't:
- **Don't** add shadows, glows, gradients or blur.
- **Don't** introduce mascots, avatars, emoji or playful chatbot ornament.
- **Don't** use Signal Blue as a fill or decoration.
- **Don't** add a second typeface for hierarchy.
- **Don't** round anything into a pill or circle.
- **Don't** use the pale Hairline as the only boundary of an interactive control; use Control Edge.
