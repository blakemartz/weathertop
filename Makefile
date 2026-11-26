# Thin wrappers; scripts/run.sh is the source of truth (scripts/run.sh help).
.PHONY: dev test test-live lint openapi fixtures lock image start stop down status logs smoke
dev:       ; scripts/run.sh dev
test:      ; scripts/run.sh test offline
test-live: ; scripts/run.sh test live
lint:      ; scripts/run.sh lint
openapi:   ; scripts/run.sh openapi
fixtures:  ; scripts/run.sh fixtures
lock:      ; scripts/run.sh lock
image:     ; scripts/run.sh image
start:     ; scripts/run.sh start
stop:      ; scripts/run.sh stop
down:      ; scripts/run.sh down
status:    ; scripts/run.sh status
logs:      ; scripts/run.sh logs
smoke:     ; scripts/run.sh smoke
