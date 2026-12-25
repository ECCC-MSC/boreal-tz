PIXI_CHECK := $(shell command -v pixi 2> /dev/null)
PIXI_CMD := $(if $(PIXI_CHECK),pixi,. r.load.dot "$${PIXI_SSM:-}" && pixi)

.PHONY: test lint typecheck build-mojo rebuild-asset check-upstream bench conda-build conda-test test-publish test-publish-build index-channel clean help

test:
	$(PIXI_CMD) run -e dev test

lint:
	$(PIXI_CMD) run -e dev lint

typecheck:
	$(PIXI_CMD) run -e dev typecheck

build-mojo:
	$(PIXI_CMD) run -e dev build-mojo-ext

rebuild-asset:
	$(PIXI_CMD) run -e dev rebuild-asset

check-upstream:
	$(PIXI_CMD) run -e dev check-upstream

bench:
	$(PIXI_CMD) run -e dev bench

conda-build:
	$(PIXI_CMD) install -e packaging
	$(PIXI_CMD) run -e packaging conda-build

conda-test:
	BOREAL_TZ_PYTHON_VERSIONS="$${BOREAL_TZ_PYTHON_VERSIONS:-3.12 3.13 3.14}" $(PIXI_CMD) run -e packaging conda-test

test-publish:
	BOREAL_TZ_TEST_PUBLISH_SOURCE=prod $(PIXI_CMD) run -e packaging test-publish

test-publish-build:
	BOREAL_TZ_TEST_PUBLISH_SOURCE=build $(PIXI_CMD) run -e packaging test-publish

index-channel:
	$(PIXI_CMD) run -e packaging index-channel

clean:
	@if [ -n "$$CI" ]; then \
		rm -rf .pixi .pixi-home .cache build dist; \
	else \
		$(PIXI_CMD) clean; \
		rm -rf build dist conda-recipe/recipe.yaml; \
	fi

help:
	@echo "test / lint / typecheck — editable pixi -e dev"
	@echo "build-mojo / rebuild-asset / check-upstream / bench"
	@echo "conda-build / conda-test / test-publish"
	@echo "Publishing is handled by GitLab CI (CMDS/ci-components/conda-publish@v1.1.0)."
