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

This plugin adds a **Detail changes** panel to the order page in the backend:

* who changed the details and when (staff user, API token, device or customer),
* per position: changed field → new value, with question texts, choice
  options and names resolved,
* invoice address: only the fields that differ from the previous change.

Users with write access to orders can also **add a note** to the order history
(e.g. what was changed and why). Notes are regular log entries and show up as
*"Note: …"* in pretix' own order history, event log and dashboard.

The plugin is activated per event and only shown to users with permission to
view orders; adding notes requires permission to change orders.

Limitations
-----------

* Only the **new** values are shown; pretix does not log the previous ones.
* Question labels reflect the *current* question text; deleted questions are
  shown as "Question #<id> (deleted)".
* Customer self-service edits are logged by pretix without the position, so
  they are shown as "Position (unknown)".
* Notes are optional. pretix offers no plugin hook to add (or enforce) a field
  on its order change forms.
* Previous values of personal data (e.g. an earlier attendee name) become
  visible to everyone who may view the order. pretix' data shredders still
  clear them (shown as "█").
* Notes are free text and are **not** cleared by pretix' data shredders.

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
check locally, you need it installed::

    pip install ruff

To check your plugin for rule violations, run::

    ruff format --check .
    ruff check .

You can auto-fix most of these issues by running::

    ruff format .
    ruff check --fix .

To automatically check for these issues before you commit, run ``./.install-hooks.sh``.
It installs a git pre-commit hook that uses your activated virtual environment
(or ``.venv`` in this directory).

Commits in this repository follow `Conventional Commits`_ and releases are
cut with `Commitizen`_ (``cz bump``), which updates the version in
``pyproject.toml`` and ``pretix_orderchangelog/__init__.py``, writes
``CHANGELOG.md`` and creates the matching git tag. The version starts at
0.0.0; while it is 0.x, breaking changes bump the minor version.


Translations
------------

German translations live in
``pretix_orderchangelog/locale/{de,de_Informal}/LC_MESSAGES/django.po``
(``de_Informal`` is pretix' informal "du" variant). After adding or changing
translatable strings:

1. ``make localegen`` updates the ``.po`` files with new/changed strings.
2. Translate the new entries in both ``.po`` files.
3. ``make`` compiles them into ``.mo`` files (not committed; the CI build and
   ``pretix-plugin-build`` compile them).

Both commands need GNU gettext (Debian package ``gettext``). The CI test
workflow runs ``make`` as well, so broken ``.po`` files fail the build.


Quick start without a pretix checkout
-------------------------------------

To run the tests and the style checks you do not need a full pretix development
setup. With `uv`_, a few commands create a throwaway environment that contains
the plugin and pretix from its git master branch::

    uv venv
    source .venv/bin/activate
    uv pip install -e . --group dev --group test
    make
    pytest tests
    ruff check .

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
