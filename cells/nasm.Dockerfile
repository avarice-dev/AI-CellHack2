# NASM for stage 2 of the cell check (cells/assemble.sh); nothing else.  Alpine 3.24 ships NASM 3.01, the
# version the cells were last checked with.  cells/check.sh builds this as cellhack2-nasm:3.01 on first use.
FROM alpine:3.24
RUN apk add --no-cache nasm=~3.01
