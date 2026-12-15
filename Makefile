PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
LIBDIR ?= $(PREFIX)/lib/octork
DATADIR ?= $(PREFIX)/share
DOCDIR ?= $(DATADIR)/doc/octork
MANDIR ?= $(DATADIR)/man
COMPLETIONDIR ?= $(DATADIR)/bash-completion/completions
SYSTEMD_USER_DIR ?= $(PREFIX)/lib/systemd/user
PYTHON ?= python3
VERSION := $(file <VERSION)
UNITS := octork@.service octork-dry@.service

.PHONY: check test install uninstall deb
check:
	$(PYTHON) -m compileall -q src tests
	$(PYTHON) -m py_compile bin/octork
	@for f in scripts/*.sh tests/*.sh completions/octork; do bash -n "$$f" || exit 1; done

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

install:
	install -Dm755 bin/octork "$(DESTDIR)$(BINDIR)/octork"
	install -Dm644 VERSION "$(DESTDIR)$(LIBDIR)/VERSION"
	install -Dm644 -t "$(DESTDIR)$(LIBDIR)/octork" src/octork/*.py
	install -Dm644 completions/octork "$(DESTDIR)$(COMPLETIONDIR)/octork"
	install -d "$(DESTDIR)$(MANDIR)/man1" "$(DESTDIR)$(SYSTEMD_USER_DIR)"
	gzip -9nc docs/octork.1 > "$(DESTDIR)$(MANDIR)/man1/octork.1.gz"
	chmod 644 "$(DESTDIR)$(MANDIR)/man1/octork.1.gz"
	@set -e; for unit in $(UNITS); do \
		sed 's|/usr/bin/octork |$(BINDIR)/octork |g' "systemd/$$unit" > "$(DESTDIR)$(SYSTEMD_USER_DIR)/$$unit"; \
		chmod 644 "$(DESTDIR)$(SYSTEMD_USER_DIR)/$$unit"; \
	done
	install -Dm644 LICENSE "$(DESTDIR)$(DOCDIR)/copyright"
	install -Dm644 README.md "$(DESTDIR)$(DOCDIR)/README.md"

uninstall:
	rm -f "$(DESTDIR)$(BINDIR)/octork" "$(DESTDIR)$(LIBDIR)/VERSION" \
		"$(DESTDIR)$(MANDIR)/man1/octork.1.gz" "$(DESTDIR)$(COMPLETIONDIR)/octork" \
		"$(DESTDIR)$(DOCDIR)/copyright" "$(DESTDIR)$(DOCDIR)/README.md"
	@for path in src/octork/*.py; do rm -f "$(DESTDIR)$(LIBDIR)/octork/$${path##*/}"; done
	@for unit in $(UNITS); do rm -f "$(DESTDIR)$(SYSTEMD_USER_DIR)/$$unit"; done

deb:
	bash scripts/build-deb.sh
