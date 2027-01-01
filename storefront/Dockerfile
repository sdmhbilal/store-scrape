# The Stencil CLI needs Node 24 and glibc 2.38, so Debian 13 (trixie). Running it here leaves the computer's own Node alone.
FROM node:24-trixie-slim
RUN npm install --global --no-audit --no-fund @bigcommerce/stencil-cli@10.2.2
WORKDIR /theme
EXPOSE 3002
