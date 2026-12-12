# =============================================================================
# OpenClaw Agent Container for Bedrock AgentCore Runtime
# Multi-stage build: builder (install everything) -> runtime (minimal image)
# =============================================================================

# Stage 1: Builder - install all dependencies and tools
FROM --platform=linux/arm64 python:3.12-slim AS builder

ARG TARGETARCH=arm64

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl unzip git && rm -rf /var/lib/apt/lists/*

# Install AWS CLI v2 (architecture-aware)
RUN if [ "$TARGETARCH" = "arm64" ] || [ "$(uname -m)" = "aarch64" ]; then \
        curl -sL "https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip" -o "/tmp/awscli.zip"; \
    else \
        curl -sL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "/tmp/awscli.zip"; \
    fi && unzip -q /tmp/awscli.zip -d /tmp && /tmp/aws/install \
    && rm -rf /tmp/aws /tmp/awscli.zip

# Install Node.js 22 (required by OpenClaw)
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y nodejs && rm -rf /var/lib/apt/lists/*

# Install OpenClaw, ClawHub CLI, and MCP servers globally via npm
# Pin the openclaw npm package to 2026.3.24 for stability; will update when #173 (2026.10.4) is merged.
# Preinstall MCP servers to prevent unpinned downloads at runtime in egress-restricted environments.
RUN npm install -g openclaw@2026.3.24 clawhub@latest @azure-devops/mcp@2.10.0 @modelcontextprotocol/server-github@2025.4.8

# Install enterprise built-in skills (Layer 1)
# These are available to all tenants with zero cold-start overhead.
# To customize: override SKILLS_PREINSTALL at build time.
# Only install skills that are assigned to positions and work without personal API keys.
# PRD-tools-skills-market Section 10: keep deep-research-pro + self-improving-agent.
# Add jina-reader (used by deep-research-pro internally) and skill-vetter (security review).
# Everything else needs personal credentials (github, notion, himalaya, gog, firecrawl, slack)
# or has no assignment (transcript, api-gateway, summarize).
# Fewer skills = faster Gateway startup (fewer tool definitions to register with Bedrock).
ARG SKILLS_PREINSTALL="deep-research-pro self-improving-agent jina-reader skill-vetter"
RUN HOME=/root && mkdir -p /root/.openclaw && \
    for skill in $SKILLS_PREINSTALL; do \
      for attempt in 1 2 3; do \
        clawhub install "$skill" --no-input --force && break; \
        echo "Retry $attempt for $skill..."; sleep 5; \
      done; \
    done; echo "Built-in skills installed: $SKILLS_PREINSTALL"

# Find and copy templates so OpenClaw can find them from any cwd
RUN mkdir -p /app/docs/reference && \
    TEMPLATE_DIR=$(find /usr/lib/node_modules /usr/local/lib/node_modules -path "*/openclaw/docs/reference/templates" -type d 2>/dev/null | head -1) && \
    if [ -n "$TEMPLATE_DIR" ]; then cp -r "$TEMPLATE_DIR" /app/docs/reference/templates; \
    else echo "WARNING: templates not found, creating empty dir" && mkdir -p /app/docs/reference/templates; fi

# Install Python dependencies
COPY agent-container/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Pre-warm V8 Compile Cache (Node.js 22+)
# Caches compiled bytecode so openclaw CLI modules load faster at runtime
RUN mkdir -p /app/.compile-cache && \
    NODE_COMPILE_CACHE=/app/.compile-cache OPENCLAW_SKIP_ONBOARDING=1 \
    openclaw agent --help > /dev/null 2>&1 || true

# Stage 2: Runtime - minimal image with only needed artifacts
FROM --platform=linux/arm64 python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends jq curl \
    && rm -rf /var/lib/apt/lists/*

# Install AWS CLI and runtime Python packages via pip
RUN pip install --no-cache-dir awscli boto3 requests mcp-atlassian==0.23.1

# Copy Node.js runtime + global modules + npm/npx from builder
COPY --from=builder /usr/bin/node /usr/bin/node
COPY --from=builder /usr/lib/node_modules /usr/lib/node_modules
COPY --from=builder /usr/bin/npm /usr/bin/npm
COPY --from=builder /usr/bin/npx /usr/bin/npx

# Re-create openclaw and MCP server symlinks (COPY resolves symlinks, breaking ESM imports)
RUN ln -sf /usr/lib/node_modules/openclaw/openclaw.mjs /usr/local/bin/openclaw && \
    ln -sf /usr/lib/node_modules/@azure-devops/mcp/dist/index.js /usr/local/bin/mcp-server-azuredevops && \
    ln -sf /usr/lib/node_modules/@modelcontextprotocol/server-github/dist/index.js /usr/local/bin/mcp-server-github && \
    chmod +x /usr/lib/node_modules/@azure-devops/mcp/dist/index.js /usr/lib/node_modules/@modelcontextprotocol/server-github/dist/index.js

# Copy V8 compile cache + templates from builder
COPY --from=builder /app/.compile-cache /app/.compile-cache
COPY --from=builder /app/docs/reference /app/docs/reference

# Copy built-in skills from builder (Layer 1)
# clawhub installs to /skills/ directory
COPY --from=builder /skills /root/.openclaw/skills

WORKDIR /app

# Copy Agent Container application files
COPY agent-container/server.py .
COPY agent-container/entrypoint.sh .
COPY agent-container/openclaw.json .
COPY agent-container/permissions.py .
COPY agent-container/identity.py .
COPY agent-container/memory.py .
COPY agent-container/observability.py .
COPY agent-container/safety.py .
COPY agent-container/skill_loader.py .
COPY agent-container/workspace_assembler.py .

# Copy auth-agent module
RUN mkdir -p /app/auth-agent
COPY auth-agent/permission_request.py /app/auth-agent/permission_request.py
COPY auth-agent/__init__.py /app/auth-agent/__init__.py

# Create directories
RUN mkdir -p /tmp/openclaw/sessions /tmp/workspace /root/.openclaw

# Make entrypoint executable
RUN chmod +x /app/entrypoint.sh

ENV OPENCLAW_SKIP_ONBOARDING=1
ENV PORT=8080

EXPOSE 8080

# Build from repo root: docker build --platform linux/arm64 -f agent-container/Dockerfile .
ENTRYPOINT ["/app/entrypoint.sh"]
