# Tab Transcribe — raccourcis courants.
.PHONY: install package test test-server test-ext clean

install:   ## Installe le serveur + service (auto GPU/CPU, zéro sudo par défaut)
	./deploy/install.sh

package:   ## Produit dist/tab-transcribe-extension-v<version>.zip
	./scripts/package-extension.sh

test: test-server test-ext  ## Lance tous les tests

test-server:  ## Tests Python du serveur
	cd server && python3 -m unittest discover -s tests -t .

test-ext:  ## Vérifie la syntaxe des scripts de l'extension
	for f in extension/*.js; do node --check "$$f"; done

clean:  ## Supprime les artefacts de packaging
	rm -rf dist
