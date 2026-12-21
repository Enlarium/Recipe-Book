# Platform

Where each part of the system runs in production. For the shape of the system itself, see [Architecture](design/architecture.md).

## Frontend

The web interface runs as a **Cloudflare Worker** (`worker/`). It serves the built page from Cloudflare's static assets and forwards `/api/*` to the backend through a Cloudflare Tunnel, so the backend opens no inbound ports. Setup: [Cloudflare deployment](deployment/cloudflare.md).

## Backend

`recipes-server`, the `recipes` admin tool and PostgreSQL run on an Oracle Cloud **VM.Standard.E2.1.Micro**:

- AMD64, a baseline of 1/8 of an OCPU (it can burst)
- 1 GB of RAM, of which PostgreSQL and the server share a budget of 512 MB
- a network-attached boot volume

The executables are built for Linux and need **glibc 2.35 or newer**: Debian 12+, Ubuntu 22.04+ or Raspberry Pi OS bookworm+. musl-based distributions such as Alpine can't run them. Builds exist for amd64 and arm64 ([Build instructions](build-instructions.md#standalone-executables)).

How the server fits in that budget, and how to set up such a machine: [Small machines](deployment/small-machines.md). Installing the executables: [Server installation](deployment/server.md).
