{{- define "kubbiai.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "kubbiai.fullname" -}}
{{- printf "%s-api" .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "kubbiai.executorName" -}}
{{- printf "%s-tool-executor" .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "kubbiai.labels" -}}
app.kubernetes.io/name: {{ include "kubbiai.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/part-of: kubbiai
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "kubbiai.apiEnv" -}}
- name: KUBBI_MODE
  value: production
- name: KUBBI_AUTH_PROVIDER
  value: oidc
- name: KUBBI_TOOL_BACKEND
  value: {{ .Values.toolGateway.backend | quote }}
- name: KUBBI_POLICY_FILE
  value: /etc/kubbiai/policy.json
- name: KUBBI_EDGE
  value: {{ .Values.toolGateway.zone | quote }}
- name: KUBBI_EXTERNAL_CONCURRENCY
  value: {{ .Values.toolGateway.externalConcurrency | quote }}
- name: KUBBI_EXTERNAL_PER_ROUTE
  value: {{ .Values.toolGateway.externalPerRoute | quote }}
- name: KUBBI_EXECUTION_TIMEOUT_SECONDS
  value: {{ .Values.toolGateway.executionTimeoutSeconds | quote }}
- name: KUBBI_ISSUER
  value: {{ required "oidc.issuer is required when api.enabled is true" .Values.oidc.issuer | quote }}
- name: KUBBI_AUDIENCE
  value: {{ .Values.oidc.audience | quote }}
- name: KUBBI_SUBJECT_CLAIM
  value: {{ .Values.oidc.subjectClaim | quote }}
{{- if .Values.oidc.jwksUrl }}
- name: KUBBI_JWKS_URL
  value: {{ .Values.oidc.jwksUrl | quote }}
{{- else if .Values.oidc.existingSecret }}
- name: KUBBI_JWKS_FILE
  value: /run/kubbiai-oidc/jwks.json
{{- else }}
{{- fail "configure oidc.jwksUrl or oidc.existingSecret (containing jwks.json)" }}
{{- end }}
- name: KUBBI_AGENT_RUNTIME
  value: {{ .Values.api.agentRuntime | quote }}
{{- if eq .Values.api.agentRuntime "codex" }}
- name: KUBBI_AGENT_MODEL
  value: {{ required "api.agentModel is required when api.agentRuntime=codex" .Values.api.agentModel | quote }}
{{- end }}
{{- if .Values.tls.secretName }}
- name: KUBBI_CA_BUNDLE
  value: /run/kubbiai-tls/ca.pem
{{- if .Values.tls.mtls }}
- name: KUBBI_CLIENT_CERT_FILE
  value: /run/kubbiai-tls/client.pem
- name: KUBBI_CLIENT_KEY_FILE
  value: /run/kubbiai-tls/key.pem
{{- end }}
{{- else if .Values.tls.mtls }}
{{- fail "tls.secretName is required when tls.mtls is true" }}
{{- end }}
- name: KUBBI_DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ required "database.existingSecret is required when api.enabled is true" .Values.database.existingSecret }}
      key: {{ .Values.database.secretKey }}
{{- end -}}

{{- define "kubbiai.apiMounts" -}}
- name: policy
  mountPath: /etc/kubbiai
  readOnly: true
{{- if and (not .Values.oidc.jwksUrl) .Values.oidc.existingSecret }}
- name: oidc
  mountPath: /run/kubbiai-oidc
  readOnly: true
{{- end }}
- name: tmp
  mountPath: /tmp
{{- if .Values.tls.secretName }}
- name: tls
  mountPath: /run/kubbiai-tls
  readOnly: true
{{- end }}
{{- end -}}

{{- define "kubbiai.apiVolumes" -}}
- name: policy
  configMap:
    name: {{ required "toolGateway.policyConfigMap is required when api.enabled is true" .Values.toolGateway.policyConfigMap }}
{{- if and (not .Values.oidc.jwksUrl) .Values.oidc.existingSecret }}
- name: oidc
  secret:
    secretName: {{ .Values.oidc.existingSecret }}
    defaultMode: 0440
{{- end }}
- name: tmp
  emptyDir:
    sizeLimit: {{ .Values.api.tmpSizeLimit | quote }}
{{- if .Values.tls.secretName }}
- name: tls
  secret:
    secretName: {{ .Values.tls.secretName }}
    defaultMode: 0440
{{- end }}
{{- end -}}
