Order changelog
===============

This is a plugin for `pretix`_.

Readable detail changes and staff notes in the order history.

Features
--------

When attendee names, question answers or the invoice address of an order are
edited ("Change details" in the backend, the customer's self-service page or
the API), pretix only writes *"The order details have been changed."* into the
order history. The changed values are stored in the log entry, but only pretix
system administrators can see them.

This plugin adds a collapsible **Detail changes** panel (closed by default) to
the order page in the backend:

* who changed the details and when (staff user, API token, device or customer),
* per position: changed field, previous value (if known) → new value, with
  question texts, choice options and names resolved,
* invoice address: only the fields that differ from the previous change,
* the **initial details** of the order (attendee data, question answers,
  invoice address) as recorded when the order was placed.

Users with write access to orders can also **add a note** (e.g. what was
changed and why). A note can optionally **refer to one detail change**; it is
then shown below that change in the panel, otherwise as its own entry in the
panel's timeline. Notes are regular log entries and also show up in pretix' own
order history, event log and dashboard as *"Note: …"* or *"Note on the detail
change of <date>: …"*.

The plugin is an **organizer-level** plugin: once enabled for an organizer it
is active in all of its events and cannot be switched off per event. The panel
is only shown to users with permission to view orders; adding notes requires
permission to change orders.

Screenshots
-----------

The panel on the order page, opened: initial details, changes with previous
values, a note linked to a change and a note on its own (demo data).

.. image:: https://raw.githubusercontent.com/et15/pretix-orderchangelog/main/docs/screenshots/panel.png
   :alt: Detail changes panel with initial details, changes with previous values and notes
   :width: 800

Collapsed by default, below the ordered items; the badge shows the number of
entries:

.. image:: https://raw.githubusercontent.com/et15/pretix-orderchangelog/main/docs/screenshots/order-page.png
   :alt: Collapsed detail changes panel on the order page
   :width: 800

Notes also appear in pretix' own order history:

.. image:: https://raw.githubusercontent.com/et15/pretix-orderchangelog/main/docs/screenshots/order-history.png
   :alt: pretix order history with the notes
   :width: 220

Stored data
-----------

The plugin has **no database tables and no migrations**. Everything is stored
as pretix log entries of the order:

* ``pretix_orderchangelog.snapshot``: written by the ``order_placed`` hook
  while the plugin is active (web shop, API, import). Same JSON shape as pretix'
  ``pretix.event.order.modified`` entries. Orders placed while the plugin was
  not active have no snapshot; the panel says so.
* ``pretix_orderchangelog.note``: ``{"note": "<text>", "refers_to": <log entry id>}``
  (``refers_to`` only if the note refers to a change; only changes of the same
  order shown in the panel can be referenced).

Previous values are **not stored**. They are derived on every panel view from
the snapshot and the earlier ``pretix.event.order.modified`` entries (the last
logged value of the same field and position).

Integrity checks
----------------

Because previous values are derived, the panel checks them:

* **No-op changes are hidden**: pretix logs some fields as changed although the
  value is identical. Known causes: number questions are logged on every form
  save (pretix compares the stored text with the submitted number), and API
  position updates log every field sent in the request (plus all answers if
  answers are sent) as soon as anything changed. Rows whose value equals the
  previous value are not shown; entries without remaining rows disappear.
  Without a known previous value (no snapshot) a no-op cannot be detected.
* **Changes outside the log**: the last logged value of every field is compared
  with the order's current data. Differences (e.g. order-level answers, other
  plugins, database edits) are listed in a warning at the top of the panel,
  marked on the affected row ("Current value differs: …") and counted in the
  panel heading, so they are visible while the panel is collapsed.
* Values are compared by type: numbers as numbers, dates/times as points in
  time, choices by option, names by their parts. Values that cannot be compared
  reliably are never reported: file uploads, shredded data ("█"), fields made
  unknown by customer edits, positions no longer in the order, and the invoice
  "transmission type" (set by pretix itself).

Both entry types can contain personal data. The plugin registers a data
shredder (*"Order changelog: initial details and notes"*) that exports them
and replaces all values with "█".

Limitations
-----------

* Previous values are only as good as pretix' log: changes that pretix does
  not log as ``pretix.event.order.modified`` are invisible (order-level question
  answers in pretix 2026.9, other plugins, database edits). The integrity check
  detects them when the current value differs from the logged one, but not
  *when* or *by whom* they happened, and not changes that were later reverted.
* Without a snapshot (orders placed while the plugin was not active), fields
  that were never logged cannot be checked.
* Customer self-service edits are logged by pretix without the position. They
  are shown as "Position (unknown)" and make previous values of the edited
  fields unknown again.
* Question labels reflect the *current* question text; deleted questions are
  shown as "Question #<id> (deleted)".
* Notes are optional. pretix offers no plugin hook to add (or enforce) a field
  on its order change forms.
* Previous values of personal data (e.g. an earlier attendee name) are visible
  to everyone who may view the order, until the data is shredded.

Development setup
-----------------

1. Make sure that you have a working `pretix development setup`_.

2. Clone this repository.

3. Activate the virtual environment you use for pretix development.

4. Execute ``pip install -e .`` within this directory to register this application with pretix's plugin registry.

5. Execute ``make`` within this directory to compile translations.

6. Restart your local pretix server. You can now use the plugin from this repository for your events by enabling it in
   the 'plugins' tab in the settings.

This plugin has CI set up to enforce a few code style rules with `Ruff`_. To
check locally, run::

    uv run ruff format --check .
    uv run ruff check .

You can auto-fix most of these issues by running::

    uv run ruff format .
    uv run ruff check --fix .

To automatically check for these issues before you commit, run ``./.install-hooks.sh``.
It installs a git pre-commit hook that uses your activated virtual environment
(or ``.venv`` in this directory).

Commits in this repository follow `Conventional Commits`_ and releases are
cut with `Commitizen`_ (``cz bump``), which updates the version in
``pyproject.toml`` and ``pretix_orderchangelog/__init__.py``, writes
``CHANGELOG.md`` and creates the matching git tag. The version starts at
0.0.0; while it is 0.x, breaking changes bump the minor version.


Screenshots for this README
---------------------------

``docs/screenshots/make_screenshots.py`` regenerates them with demo data: it
sets up a throwaway pretix instance, places an order through the REST API and
changes it through pretix' real pages in a browser::

    uv sync --group test
    uv run --with playwright playwright install chromium
    uv run --with playwright python docs/screenshots/make_screenshots.py

Translations
------------

German translations live in
``pretix_orderchangelog/locale/{de,de_Informal}/LC_MESSAGES/django.po``
(``de_Informal`` is pretix' informal "du" variant). After adding or changing
translatable strings:

1. ``uv run make localegen`` updates the ``.po`` files with new/changed strings.
2. Translate the new entries in both ``.po`` files.
3. ``uv run make`` compiles them into ``.mo`` files (not committed; CI and
   ``pretix-plugin-build`` compile them).

Both commands need GNU gettext (Debian package ``gettext``). The CI test
workflow runs ``make`` as well, so broken ``.po`` files fail the build.


Releasing
---------

Releases are published by ``.github/workflows/publish.yml`` when a version tag
(``v*``) is pushed: tests and style checks, build, upload to PyPI and a GitHub
Release with the wheel, the source package and notes from the changelog.

One-time setup:

1. On PyPI, add a *pending trusted publisher* for the project
   ``pretix-orderchangelog`` with owner ``et15``, repository
   ``pretix-orderchangelog``, workflow ``publish.yml`` and environment ``pypi``.
   No API token is needed.
2. On GitHub, create the environment ``pypi`` (Settings → Environments),
   optionally with required reviewers to approve each upload.

Cutting a release from ``main``::

    uv run cz bump          # version, CHANGELOG.md and tag vX.Y.Z
    git push --follow-tags  # triggers the release workflow

The workflow refuses to publish if the tag does not match ``__version__``.
Running it manually ("Run workflow") does a dry run: tests, style and build,
without publishing.

Quick start without a pretix checkout
-------------------------------------

To run the tests and the style checks you do not need a full pretix development
setup. With `uv`_, a few commands create a throwaway environment that contains
the plugin and the latest pretix release::

    uv sync --group test
    uv run make
    uv run pytest tests
    uv run ruff format --check .
    uv run ruff check .

``make`` needs GNU gettext (Debian package ``gettext``). To try the plugin in a
running pretix, use the development setup above instead.


License
-------


Copyright 2026 et15

Released under the terms of the Apache License 2.0



.. _pretix: https://github.com/pretix/pretix
.. _pretix development setup: https://docs.pretix.eu/en/latest/development/setup.html
.. _Ruff: https://docs.astral.sh/ruff/
.. _uv: https://docs.astral.sh/uv/
.. _Conventional Commits: https://www.conventionalcommits.org/
.. _Commitizen: https://commitizen-tools.github.io/commitizen/
