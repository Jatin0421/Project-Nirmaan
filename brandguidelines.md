# PROJECT NIRMAAN — BRAND GUIDELINES

## 1. DOCUMENT PURPOSE

This document defines the approved brand and product-experience direction for **Project Nirmaan**.

It is intended to be used by the Antigravity/Gemini application-building workflow alongside `gemini.md`.

These guidelines control the visual and interaction language of the application.

They do NOT override the authoritative Project Nirmaan functional requirements.

If a visual decision conflicts with accessibility, safety, approved functionality, or child usability:

**Accessibility, safety and approved requirements take priority.**

---

# 2. BRAND IDENTITY

## Brand name

**NIRMAAN**

Use the brand name consistently.

Do not alter the official spelling to:

- Nirmaan AI
- Nirmaan Therapy
- Nirmaan Medical
- Nirmaan Diagnosis
- Nirmaan Care

unless the project owner explicitly approves such a naming change.

## Product description

**Adaptive Educational & Rehabilitation Web Platform for Children with Developmental and Learning Disabilities**

Use this description when a formal product description is required.

---

# 3. BRAND POSITIONING

Nirmaan should communicate:

- Support
- Learning
- Growth
- Accessibility
- Personalization
- Confidence
- Professional involvement
- Safe and structured practice

Nirmaan should NOT visually or verbally communicate:

- Medical diagnosis
- Medical cure
- Clinical replacement
- Teacher replacement
- Therapist replacement
- Autonomous clinical decision-making
- Competitive gaming
- Addictive engagement

The product is a supportive platform operating with appropriate professional oversight.

---

# 4. CORE BRAND IDEA

The core product story is:

**Assess → Personalize → Practice → Measure → Adapt → Report**

This should influence product hierarchy and UX.

The interface should make the journey feel like:

```text
Understand the learner
        ↓
Choose appropriate practice
        ↓
Practice
        ↓
Receive understandable feedback
        ↓
Track progress
        ↓
Adapt future practice
        ↓
Review with professionals
```

Do not reduce the brand to “a collection of games”.

---

# 5. BRAND PERSONALITY

Nirmaan should feel:

### Child-facing
- Friendly
- Calm
- Encouraging
- Clear
- Welcoming
- Non-judgmental
- Playful in a controlled way

### Professional-facing
- Trustworthy
- Structured
- Clear
- Evidence-informed
- Data-aware
- Responsible
- Professional

### Overall

**Warm + Accessible + Structured + Purposeful**

Avoid making the product childish for teachers/therapists or clinical-looking for children.

---

# 6. VISUAL DESIGN PRINCIPLES

## Principle 1 — Accessibility first

Visual design must support actual usability.

Prioritize:

1. Accessibility
2. Usability
3. Learning objective
4. Personalization
5. Engagement
6. Visual aesthetics

## Principle 2 — Attractive does not mean overloaded

Avoid excessive:

- Colours
- Animation
- Moving objects
- Decorative graphics
- Notifications
- Visual effects

especially in child-facing activity screens.

## Principle 3 — Purposeful visual hierarchy

Every major visual element should have a purpose.

Prefer:

- Clear headings
- Large primary actions
- Simple cards
- Strong spacing
- Clear grouping
- Familiar icons
- Short instructions

Avoid:

- Dense dashboards for children
- Decorative clutter
- Competing primary actions
- Tiny controls
- Long blocks of instructions

---

# 7. COLOUR DIRECTION

The project context requires a child-friendly, attractive interface and supports an RGB-oriented visual experience, but it does NOT define an official fixed brand colour palette.

Therefore:

### Approved direction

Use a:

**Friendly, child-appropriate, accessible colour system**

with:

- Clear contrast
- Controlled saturation
- Meaningful colour usage
- Consistent semantic states

### Do NOT invent an official brand palette

Do not present arbitrary hex values as “official Nirmaan colours”.

If exact brand colours are required for implementation, mark them as:

**PENDING BRAND APPROVAL**

until the project owner explicitly approves them.

### Semantic colour use

Colour may communicate:

- Success
- Error
- Warning
- Information
- Selected state
- Disabled state
- Progress

But never rely on colour alone to communicate meaning.

Pair colour with:

- Text
- Icons
- Shape
- Position
- Audio where appropriate

---

# 8. CONTRAST

Use accessible contrast as a core requirement.

Child-facing controls must remain easy to identify.

Avoid:

- Low-contrast text
- Text over visually busy backgrounds
- Pale controls
- Colour combinations that make instructions difficult to read

High-contrast mode should be supported where approved by the implementation.

---

# 9. TYPOGRAPHY

The project does not specify an official Nirmaan font family.

Therefore:

- Use a highly readable interface font.
- Prefer clear sans-serif typography for digital interfaces.
- Maintain large readable text.
- Use strong hierarchy.
- Avoid decorative fonts for instructions.
- Do not claim a specific font is the official Nirmaan typeface unless approved.

For child-facing screens:

- Large text
- Short labels
- Clear line spacing
- Strong hierarchy
- Minimal text density

For professional screens:

- Clear data hierarchy
- Readable tables
- Legible charts
- Scannable labels

---

# 10. LOGO RULE

No official Nirmaan logo specification is defined in the provided project requirements.

Therefore:

- Do not invent an official logo.
- Do not create a fake logo and label it official.
- Do not alter a provided approved logo.
- If no logo asset exists, use the text **NIRMAAN** as the temporary brand mark where necessary.
- Keep the logo area simple and unobtrusive.

If a real logo asset is supplied later, use the supplied asset as the source of truth.

---

# 11. ICONOGRAPHY

Icons should be:

- Simple
- Recognizable
- Consistent
- Touch-friendly
- Accessible

For child interfaces, icons may be paired with text.

Example:

`📚 Activities`

rather than relying on an unfamiliar icon alone.

Do not use icons merely for decoration.

Avoid excessive icon density.

---

# 12. BUTTONS AND TOUCH TARGETS

Buttons must support finger/touch interaction.

Prefer:

- Large touch targets
- Clear labels
- Rounded or comfortably shaped controls
- Strong visual states
- Adequate spacing

Important child actions should be easy to locate.

Avoid:

- Tiny buttons
- Closely packed controls
- Ambiguous icon-only actions
- Destructive actions placed beside primary actions

---

# 13. CARDS AND PANELS

Cards can be used for:

- Activities
- Progress
- Recommendations
- Skills
- Reports
- Child information

Child activity cards should contain only the information necessary to choose and understand the activity.

Professional cards may contain more detailed metrics.

Do not turn every element into a card. Maintain visual hierarchy.

---

# 14. CHILD INTERFACE STYLE

The child interface is:

**Tablet-first + touch-first + low-density + clear + encouraging**

Prioritize:

- Large activity controls
- Simple navigation
- Clear instructions
- Visual examples
- Friendly illustrations where useful
- Audio support where appropriate
- Minimal distractions
- Immediate understandable feedback

Avoid:

- Dense analytics
- Long menus
- Complex settings
- Small text
- Excessive motion
- Competitive ranking systems

---

# 15. PROFESSIONAL INTERFACE STYLE

Teacher and therapist interfaces should be:

- Structured
- Clear
- Professional
- Data-readable
- Responsive
- Accessible

They may use:

- Tables
- Charts
- Progress indicators
- Filters where approved
- Detailed performance information
- Assessment records
- Recommendation review controls

Do not expose professional information to child users unless explicitly appropriate.

---

# 16. PARENT INTERFACE STYLE

Parent-facing screens should prioritize:

- Clarity
- Progress visibility
- Simple summaries
- Understandable activity completion
- Appropriate reports

Do not expose professional assessment or therapy-control functionality unless explicitly approved.

---

# 17. FEEDBACK DESIGN

Feedback should be:

- Immediate
- Understandable
- Encouraging
- Non-shaming
- Accessible

Examples of appropriate style:

- “Good work!”
- “Try again.”
- “Let’s try an easier one.”
- “You completed this activity.”

Avoid:

- Humiliating language
- Negative labels
- Fear-based messaging
- Aggressive failure animations
- Pressure-based streak messaging

Do not imply that a score represents a medical or diagnostic judgement.

---

# 18. PROGRESS VISUALIZATION

Progress displays should communicate learning information clearly.

Suitable forms may include:

- Progress bars
- Simple charts
- Skill summaries
- Completion indicators
- Historical trend views for professionals

Child-facing progress should remain simple.

Professional-facing progress may be more detailed.

Do not invent percentages or performance values when real data is unavailable.

Clearly distinguish:

- Actual data
- Example/mock data

---

# 19. ADAPTIVE RECOMMENDATION UI

Recommendations should be explainable.

A recommendation component should communicate, where appropriate:

**Recommendation**

> Practice an easier sub-level.

**Reason**

> Recent performance indicates difficulty with the current activity level.

Do not show opaque claims such as:

> “AI knows what your child needs.”

Do not imply clinical authority.

Use:

- Recommendation
- Reason
- Current evidence/metric where appropriate
- Professional review status
- Approve / Modify / Reject where the role has that permission

---

# 20. ACTIVITY SCREEN DESIGN

Each activity should make these clear:

1. What should I do?
2. What is the main interaction?
3. What is the current task?
4. How do I submit/continue?
5. What happened after completion?

Prefer this hierarchy:

```text
Activity title
      ↓
Short instruction
      ↓
Main visual/task
      ↓
Primary interaction
      ↓
Feedback
      ↓
Continue / Retry
```

Do not clutter the activity screen with unnecessary navigation.

---

# 21. AUDIO / VOICE

Audio is an accessibility/support mechanism, not decoration.

Where implemented, use it for:

- Voice instructions
- Pronunciation examples
- Read-aloud support
- Text-to-speech where appropriate
- Feedback where useful

Provide visual alternatives where necessary.

Do not force audio when the task does not require it.

Do not claim speech assessment is clinical-grade.

---

# 22. ANIMATION

Animation must be:

**Light, purposeful and optional where appropriate.**

Suitable uses:

- Showing interaction
- Guiding attention
- Providing feedback
- Supporting visual tracking activities
- Showing simple transitions

Avoid:

- Constant motion
- Flashing
- Distracting backgrounds
- Decorative moving elements
- Excessive celebration effects

Visual load must remain appropriate for children.

---

# 23. ILLUSTRATION AND IMAGERY

Images should be:

- Clear
- Friendly
- Age-appropriate
- Purposeful
- Easy to recognize

Animals and vehicles may be used as recurring visual themes because they can support engagement and learning objectives.

They should not become visual clutter.

Do not use imagery that implies:

- Medical diagnosis
- Medical cure
- Clinical treatment
- Fear
- Shame
- Stereotyping

---

# 24. CONTENT TONE

Use language that is:

- Simple
- Positive
- Respectful
- Clear
- Encouraging
- Age-appropriate

Avoid:

- Medicalized language in child-facing instructions
- Complex professional terminology for children
- Blame
- Shame
- Fear
- Overly competitive language

Professional screens may use appropriate technical terminology.

---

# 25. ACCESSIBILITY COPY RULES

Instructions should be:

- Short
- Direct
- Concrete

Prefer:

> “Tap the apple.”

over:

> “Please identify the appropriate visual representation by selecting the corresponding object.”

For children, use:

- One instruction at a time
- Familiar vocabulary
- Visual reinforcement
- Audio support where appropriate

---

# 26. NAVIGATION

Child navigation must remain minimal.

Preferred conceptual structure:

```text
Home
My Activities
Progress
Settings
```

Additional activity categories can be surfaced through the home/activity interface where approved.

Do not create deep navigation trees for children.

Professional navigation may include approved areas such as:

- Children
- Assessments
- Activities
- Progress
- Reports
- Recommendations
- Settings

Only implement sections that are actually approved and supported.

---

# 27. EMPTY STATES

Empty states must be calm and informative.

Examples:

- No activities assigned yet.
- No progress data available yet.
- No recommendation is available yet.
- No report has been generated yet.

Do not fabricate data to make an empty screen look complete.

---

# 28. ERROR STATES

Errors should:

- Explain what happened simply
- Tell the user what can be done next
- Avoid technical jargon where possible
- Avoid blame

Child example:

> “Something went wrong. Let’s try again.”

Professional example:

> “The activity result could not be saved. Please retry.”

Never expose sensitive technical information to children.

---

# 29. DIGITAL WELLBEING

The visual system must support healthy, purposeful sessions.

Avoid:

- Endless feeds
- Infinite play
- Pressure-based streaks
- Loot-box systems
- Random reward loops
- Addictive engagement patterns

Sessions should generally align with centre-defined short sessions, such as approximately 15–20 minutes, subject to professional recommendation.

---

# 30. MEDICAL / CLINICAL BRAND SAFETY

Never use visual or marketing language that implies Nirmaan:

- Diagnoses disabilities
- Cures disabilities
- Provides medical treatment
- Replaces clinicians
- Provides clinically validated diagnosis unless separately validated
- Provides automatic clinical assessment

For amblyopia-related activities use:

**Supportive visual-motor activities**

not:

**Amblyopia treatment**

For disability-related content use:

**Support / learning / rehabilitation-support / practice**

rather than diagnostic claims.

---

# 31. AI BRAND LANGUAGE

Current Nirmaan adaptation is:

**Rule-based adaptive recommendation**

Acceptable language:

- Adaptive recommendations
- Personalized activities
- Performance-based adaptation
- Rule-based recommendation
- Personalized learning path
- Explainable recommendation

Avoid unless future implementation genuinely supports it:

- Machine-learning model
- Predictive AI
- Deep learning
- AI diagnosis
- AI therapist
- Autonomous clinical decision-making

---

# 32. RESPONSIVE BRAND BEHAVIOUR

The brand experience must remain coherent across:

- Desktop
- Laptop
- Tablet
- Mobile where supported

Do not simply scale down desktop screens.

### Tablet

Primary child experience.

### Mobile

Support where practical.

### Desktop/laptop

Primary professional workspace where appropriate.

---

# 33. DESIGN SYSTEM CONSISTENCY

Keep these consistent throughout the application:

- Typography hierarchy
- Button behaviour
- Spacing
- Icon style
- Card treatment
- Input treatment
- Feedback states
- Navigation behaviour
- Accessibility patterns
- Error states
- Empty states
- Progress visualization

Do not create a different visual language for every module.

---

# 34. BRAND ASSET RULE

Only use approved assets supplied by the project owner.

Do not fabricate:

- Official logos
- Official brand colours
- Official mascots
- Official slogans
- Official certificates
- Official partner logos

If an asset is missing:

**Use a neutral temporary treatment and clearly mark the asset as pending.**

---

# 35. PENDING BRAND DECISIONS

The following are NOT specified by the authoritative project context and therefore must not be presented as official:

- Exact primary colour
- Exact secondary colour
- Exact accent palette
- Exact font family
- Logo design
- Logo geometry
- Official mascot
- Official slogan/tagline
- Official illustration style
- Exact icon library
- Exact design-token values

When any of these materially affects implementation, ask the project owner for approval.

---

# 36. BRAND QUALITY CHECK

Before considering a screen visually complete, verify:

### Identity
- NIRMAAN is used consistently.
- No unapproved logo or slogan exists.

### Accessibility
- Text is readable.
- Contrast is sufficient.
- Controls are touch-friendly.
- Colour is not the only information channel.
- Instructions are clear.

### Child usability
- Screen is not overloaded.
- Primary action is obvious.
- Navigation is simple.
- Motion is purposeful.

### Professional usability
- Information hierarchy is clear.
- Tables/charts remain readable.
- Data is not fabricated.

### Safety
- No diagnostic or curative claims.
- No AI/ML overclaiming.
- No addictive engagement mechanics.

### Consistency
- Components follow the same design language.
- Responsive behaviour is intentional.
- Error/empty/success states are consistent.

---

# 37. FINAL BRAND PRINCIPLE

Nirmaan should visually communicate:

**“A safe, accessible, personalized space where children can learn, practice and grow, while teachers, therapists and parents can understand progress and support the learning journey.”**

The visual design must remain:

**Accessible → Clear → Supportive → Purposeful → Personalized → Engaging**

Do not sacrifice accessibility or project correctness for visual novelty.

## FINAL RULE

**If an exact brand decision is not documented, do not invent it and call it official. Ask or use a clearly temporary neutral treatment.**

The brand exists to support the Nirmaan product purpose — not to override it.
