PREFIX ?= /usr/local
DESTDIR ?=
PYTHON ?= python3
APP_ID = io.github.maxir3.Rescuemap

DATADIR = $(DESTDIR)$(PREFIX)/share
LIBDIR = $(DATADIR)/rescuemap
BINDIR = $(DESTDIR)$(PREFIX)/bin

.PHONY: run test check install uninstall clean

run:
	$(PYTHON) -m rescuemap

test:
	$(PYTHON) -m unittest discover -s tests -t .

check: test
	$(PYTHON) -m compileall -q rescuemap tests
	desktop-file-validate data/$(APP_ID).desktop

install:
	install -d $(LIBDIR)/rescuemap
	install -m 644 rescuemap/*.py rescuemap/style.css $(LIBDIR)/rescuemap/
	install -d $(BINDIR)
	printf '%s\n' '#!/usr/bin/env $(PYTHON)' 'import sys' \
	  'sys.path.insert(0, "$(PREFIX)/share/rescuemap")' \
	  'from rescuemap.app import main' 'sys.exit(main())' > $(BINDIR)/rescuemap
	chmod 755 $(BINDIR)/rescuemap
	install -Dm 644 data/$(APP_ID).desktop \
	  $(DATADIR)/applications/$(APP_ID).desktop
	install -Dm 644 data/icons/hicolor/scalable/apps/$(APP_ID).svg \
	  $(DATADIR)/icons/hicolor/scalable/apps/$(APP_ID).svg

uninstall:
	rm -rf $(LIBDIR)
	rm -f $(BINDIR)/rescuemap
	rm -f $(DATADIR)/applications/$(APP_ID).desktop
	rm -f $(DATADIR)/icons/hicolor/scalable/apps/$(APP_ID).svg

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
