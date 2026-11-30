// Copyright 2026 The Sigstore Authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

// Package forgejosubject implements a Fulcio identity provider for the
// Forgejo Actions OIDC issuer. It issues a certificate whose Subject
// Alternative Name is the LITERAL `sub` claim of the verified ID token
// (format `repo:{owner}/{repo}:ref:{ref}`), and additionally binds issuance
// to a specific workflow by requiring the issuer-signed `workflow` and
// `workflow_ref` claims to match pinned literals.
//
// Security contract (fail-closed):
//   - `iss` and `aud` are verified upstream by the OIDC verifier
//     (coreos/go-oidc) against the issuer's discovery document and the
//     configured ClientID. A token that does not carry the exact configured
//     issuer/audience is rejected before this provider is reached.
//   - `sub` must equal the pinned `Subject` from the issuer configuration,
//     and is issued as the certificate SAN via an RFC 5280 OtherName
//     GeneralName (OID 1.3.6.1.4.1.57264.1.7). The subject is NOT parsed or
//     reconstructed as a URI: it is embedded as an opaque UTF-8 string.
//   - `workflow` and `workflow_ref` must equal the pinned `Workflow` and
//     `WorkflowRef` from the issuer configuration. A missing, empty, or
//     mismatching claim is rejected, which refuses issuance for any OTHER
//     workflow that shares the same iss/aud/sub/repo/ref.
//   - Values are taken ONLY from the signed ID token claims, never from the
//     CSR / request body / HTTP headers. No subject, workflow, ref, or SAN
//     is accepted from the request.
package forgejosubject

import (
	"context"
	"crypto/x509"
	"errors"
	"fmt"

	"github.com/coreos/go-oidc/v3/oidc"
	"github.com/sigstore/fulcio/pkg/certificate"
	"github.com/sigstore/fulcio/pkg/config"
	"github.com/sigstore/fulcio/pkg/identity"
	"github.com/sigstore/sigstore/pkg/cryptoutils"
)

// principal is the identity.Principal produced for a verified Forgejo Actions
// ID token. Its Name (used as the proof-of-possession challenge) and its
// certificate SAN are both the exact `sub` claim.
type principal struct {
	// issuer is the verified `iss` claim.
	issuer string
	// subject is the exact `sub` claim, pinned against configuration.
	subject string
	// workflow is the exact `workflow` claim, pinned against configuration.
	workflow string
	// workflowRef is the exact `workflow_ref` claim, pinned against configuration.
	workflowRef string
}

// PrincipalFromIDToken validates the signed Forgejo Actions claims against the
// pinned issuer configuration and returns a principal, or an error (refusal to
// issue) if any binding is missing or mismatched.
func PrincipalFromIDToken(ctx context.Context, token *oidc.IDToken) (identity.Principal, error) {
	iss, ok := config.FromContext(ctx).GetIssuer(token.Issuer)
	if !ok {
		return nil, errors.New("invalid configuration for OIDC ID Token issuer")
	}

	// The pinned subject/workflow/workflow_ref MUST be present. An empty pin is
	// a misconfiguration and must fail closed, never fall back to a permissive
	// accept-any mode.
	if iss.Subject == "" {
		return nil, errors.New("forgejo-subject issuer requires a pinned Subject (sub) in configuration")
	}
	if iss.Workflow == "" {
		return nil, errors.New("forgejo-subject issuer requires a pinned Workflow in configuration")
	}
	if iss.WorkflowRef == "" {
		return nil, errors.New("forgejo-subject issuer requires a pinned WorkflowRef in configuration")
	}

	// `sub` — the token Subject — must match the pinned subject exactly.
	// The certificate SAN is this exact string.
	if token.Subject != iss.Subject {
		return nil, fmt.Errorf("sub claim %q does not match pinned subject", token.Subject)
	}

	// `workflow` and `workflow_ref` are issuer-signed claims (NOT request
	// fields). Read them from the verified token only.
	var claims struct {
		Workflow    string `json:"workflow"`
		WorkflowRef string `json:"workflow_ref"`
	}
	if err := token.Claims(&claims); err != nil {
		return nil, fmt.Errorf("failed to read forgejo workflow claims: %w", err)
	}
	if claims.Workflow != iss.Workflow {
		return nil, errors.New("workflow claim missing or does not match the pinned workflow")
	}
	if claims.WorkflowRef != iss.WorkflowRef {
		return nil, errors.New("workflow_ref claim missing or does not match the pinned workflow_ref")
	}

	return &principal{
		issuer:      token.Issuer,
		subject:     token.Subject,
		workflow:    claims.Workflow,
		workflowRef: claims.WorkflowRef,
	}, nil
}

// Name returns the exact subject; this is the value the client signs as the
// proof of possession (challenge claim `sub`).
func (p *principal) Name(_ context.Context) string {
	return p.subject
}

// Embed sets the certificate Subject Alternative Name to the literal subject
// as an OtherName GeneralName (OID 1.3.6.1.4.1.57264.1.7), plus the standard
// Fulcio issuer/subject extensions. The subject is NOT parsed or reconstructed
// as a URI, and the SAN is never expanded or taken from the request.
func (p *principal) Embed(_ context.Context, cert *x509.Certificate) error {
	// Literal SAN via OtherName (RFC 5280 GeneralName otherName [0]). The value
	// is the exact `sub` string; cosign matches it via --certificate-identity
	// through cryptoutils.GetSubjectAlternateNames / UnmarshalOtherNameSAN.
	otherNameSAN, err := cryptoutils.MarshalOtherNameSAN(p.subject, true)
	if err != nil {
		return fmt.Errorf("failed to marshal OtherName SAN: %w", err)
	}
	cert.ExtraExtensions = append(cert.ExtraExtensions, *otherNameSAN)

	// Standard Fulcio OIDC issuer + subject extensions (1.3.6.1.4.1.57264.1.8 /
	// 1.3.6.1.4.1.57264.1.24), so --certificate-oidc-issuer and subject
	// provenance remain readable by cosign.
	exts, err := certificate.Extensions{
		Issuer:  p.issuer,
		Subject: p.subject,
	}.Render()
	if err != nil {
		return fmt.Errorf("failed to render certificate extensions: %w", err)
	}
	cert.ExtraExtensions = append(cert.ExtraExtensions, exts...)

	return nil
}
