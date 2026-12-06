"""Independent acceptance suite for synthetic reel media.

The package never imports :mod:`reelcrossing`.  Expectations come from
:mod:`verification.reference`, which reads only an import manifest; the
service is exercised through its public loopback HTTP contract by
:mod:`verification.harness`.  See :mod:`verification.__main__` for the CLI.
"""
