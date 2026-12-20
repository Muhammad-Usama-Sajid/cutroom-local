"""Tests of the AI Template Studio extension.

Run from the repository root (the editor's modules are needed only by the install tests):

    $env:QT_QPA_PLATFORM='offscreen'
    .\\.venv\\Scripts\\python.exe -B -m unittest discover -s extensions/template-studio/tests -t extensions/template-studio

``-t`` is the package folder, not the repository root: the root holds both ``extensions.py`` (the app's module) and
the ``extensions/`` folder, so a test module named ``extensions.template-studio...`` could never import.
"""
