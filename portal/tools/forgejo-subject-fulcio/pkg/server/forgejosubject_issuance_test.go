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

package server

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"fmt"
	"testing"
	"time"

	"github.com/go-jose/go-jose/v4"
	"github.com/go-jose/go-jose/v4/jwt"
	"github.com/sigstore/fulcio/pkg/certificate"
	"github.com/sigstore/fulcio/pkg/config"
	"github.com/sigstore/fulcio/pkg/generated/protobuf"
	"github.com/sigstore/sigstore/pkg/cryptoutils"
)

// forgejoTokenClaims are the issuer-signed workflow-specific claims required by
// the forgejo-subject issuance contract (§43, rework #245).
type forgejoTokenClaims struct {
	Workflow    string `json:"workflow"`
	WorkflowRef string `json:"workflow_ref"`
}

// The pinned issuance literals (owner decision #162 comment 12512, §43).
const (
	forgejoSubject     = "repo:aiopslab/otus-diplom:ref:refs/heads/main"
	forgejoWorkflow    = "p8c-portal-forgejo-release.yml"
	forgejoWorkflowRef = "aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main"
	forgejoAudience    = "sigstore"
)

func forgejoConfig(issuerURL string) (*config.FulcioConfig, error) {
	return config.Read(fmt.Appendf(nil, `{
		"OIDCIssuers": {
			%q: {
				"IssuerURL": %q,
				"ClientID": %q,
				"Type": "forgejo-subject",
				"Subject": %q,
				"Workflow": %q,
				"WorkflowRef": %q
			}
		}
	}`, issuerURL, issuerURL, forgejoAudience, forgejoSubject, forgejoWorkflow, forgejoWorkflowRef))
}

func mintForgejoToken(t *testing.T, signer jose.Signer, iss, sub, aud, workflow, workflowRef string) string {
	t.Helper()
	tok, err := jwt.Signed(signer).Claims(jwt.Claims{
		Issuer:   iss,
		IssuedAt: jwt.NewNumericDate(time.Now()),
		Expiry:   jwt.NewNumericDate(time.Now().Add(30 * time.Minute)),
		Subject:  sub,
		Audience: jwt.Audience{aud},
	}).Claims(forgejoTokenClaims{Workflow: workflow, WorkflowRef: workflowRef}).Serialize()
	if err != nil {
		t.Fatalf("Serialize() = %v", err)
	}
	return tok
}

// TestForgejoSubjectIssuancePositive proves the real issuance path (gRPC
// CreateSigningCertificate -> IssuerPool -> forgejo-subject -> file/ephemeral CA)
// issues a certificate whose SAN is the EXACT literal `sub` as an OtherName
// GeneralName, with the standard Fulcio issuer/subject extensions.
func TestForgejoSubjectIssuancePositive(t *testing.T) {
	signer, issuerURL := newOIDCIssuer(t)
	cfg, err := forgejoConfig(issuerURL)
	if err != nil {
		t.Fatalf("forgejoConfig() = %v", err)
	}

	tok := mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, forgejoWorkflow, forgejoWorkflowRef)

	ctClient, eca := createCA(cfg, t)
	ctx := context.Background()
	srv, conn := setupGRPCForTest(t, cfg, ctClient, eca)
	defer func() { srv.Stop(); conn.Close() }()
	client := protobuf.NewCAClient(conn)

	pubBytes, proof := generateKeyAndProof(forgejoSubject, t)
	resp, err := client.CreateSigningCertificate(ctx, &protobuf.CreateSigningCertificateRequest{
		Credentials: &protobuf.Credentials{
			Credentials: &protobuf.Credentials_OidcIdentityToken{OidcIdentityToken: tok},
		},
		Key: &protobuf.CreateSigningCertificateRequest_PublicKeyRequest{
			PublicKeyRequest: &protobuf.PublicKeyRequest{
				PublicKey:         &protobuf.PublicKey{Content: pubBytes},
				ProofOfPossession: proof,
			},
		},
	})
	if err != nil {
		t.Fatalf("CreateSigningCertificate() = %v", err)
	}

	leafCert := verifyResponse(resp, eca, issuerURL, forgejoSubject, t)

	// The SAN must be the exact literal subject as an OtherName GeneralName.
	otherName, err := cryptoutils.UnmarshalOtherNameSAN(leafCert.Extensions)
	if err != nil {
		t.Fatalf("no OtherName SAN in issued certificate: %v", err)
	}
	if otherName != forgejoSubject {
		t.Fatalf("SAN OtherName = %q, want %q", otherName, forgejoSubject)
	}
	if len(leafCert.URIs) != 0 {
		t.Fatalf("unexpected URI SANs (should be OtherName only): %v", leafCert.URIs)
	}
}

// TestForgejoSubjectIssuanceNegative proves that issuance is refused for every
// tampered binding: wrong signature, wrong iss/aud/sub, missing/wrong
// workflow/workflow_ref, and — critically — the same sub with a DIFFERENT
// workflow (the exact case the Architect review #244 required).
func TestForgejoSubjectIssuanceNegative(t *testing.T) {
	signer, issuerURL := newOIDCIssuer(t)
	evilSigner, _ := newOIDCIssuer(t) // independent key -> invalid signature
	cfg, err := forgejoConfig(issuerURL)
	if err != nil {
		t.Fatalf("forgejoConfig() = %v", err)
	}

	tests := map[string]struct {
		token string
	}{
		`wrong signature (foreign key)`: {
			token: mintForgejoToken(t, evilSigner, issuerURL, forgejoSubject, forgejoAudience, forgejoWorkflow, forgejoWorkflowRef),
		},
		`wrong iss`: {
			token: mintForgejoToken(t, signer, "https://evil.example.com/api/actions", forgejoSubject, forgejoAudience, forgejoWorkflow, forgejoWorkflowRef),
		},
		`wrong aud`: {
			token: mintForgejoToken(t, signer, issuerURL, forgejoSubject, "other-audience", forgejoWorkflow, forgejoWorkflowRef),
		},
		`wrong sub (other repo)`: {
			token: mintForgejoToken(t, signer, issuerURL, "repo:aiopslab/other-repo:ref:refs/heads/main", forgejoAudience, forgejoWorkflow, forgejoWorkflowRef),
		},
		`wrong sub (other ref)`: {
			token: mintForgejoToken(t, signer, issuerURL, "repo:aiopslab/otus-diplom:ref:refs/heads/dev", forgejoAudience, forgejoWorkflow, forgejoWorkflowRef),
		},
		`sub with event suffix`: {
			token: mintForgejoToken(t, signer, issuerURL, "repo:aiopslab/otus-diplom:ref:refs/heads/main:event", forgejoAudience, forgejoWorkflow, forgejoWorkflowRef),
		},
		`missing workflow`: {
			token: mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, "", forgejoWorkflowRef),
		},
		`wrong workflow`: {
			token: mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, "other-workflow.yml", forgejoWorkflowRef),
		},
		`missing workflow_ref`: {
			token: mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, forgejoWorkflow, ""),
		},
		`wrong workflow_ref`: {
			token: mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, forgejoWorkflow, "aiopslab/otus-diplom/.forgejo/workflows/other-workflow.yml@refs/heads/main"),
		},
		`same sub, DIFFERENT workflow (workflow_ref discriminates)`: {
			token: mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, "other-workflow.yml", "aiopslab/otus-diplom/.forgejo/workflows/other-workflow.yml@refs/heads/main"),
		},
	}

	for name, test := range tests {
		t.Run(name, func(t *testing.T) {
			ctClient, eca := createCA(cfg, t)
			ctx := context.Background()
			srv, conn := setupGRPCForTest(t, cfg, ctClient, eca)
			defer func() { srv.Stop(); conn.Close() }()
			client := protobuf.NewCAClient(conn)

			pubBytes, proof := generateKeyAndProof(forgejoSubject, t)
			resp, err := client.CreateSigningCertificate(ctx, &protobuf.CreateSigningCertificateRequest{
				Credentials: &protobuf.Credentials{
					Credentials: &protobuf.Credentials_OidcIdentityToken{OidcIdentityToken: test.token},
				},
				Key: &protobuf.CreateSigningCertificateRequest_PublicKeyRequest{
					PublicKeyRequest: &protobuf.PublicKeyRequest{
						PublicKey:         &protobuf.PublicKey{Content: pubBytes},
						ProofOfPossession: proof,
					},
				},
			})
			if err == nil {
				t.Fatalf("expected issuance to be REFUSED, got certificate response %v", resp)
			}
		})
	}
}

// TestForgejoSubjectBodyDoesNotOverrideClaims proves that the CSR / request
// body cannot influence the SAN: a CSR carrying an attacker-controlled
// subject and DNS SAN is ignored, and the issued certificate's SAN remains the
// exact token `sub`.
func TestForgejoSubjectBodyDoesNotOverrideClaims(t *testing.T) {
	signer, issuerURL := newOIDCIssuer(t)
	cfg, err := forgejoConfig(issuerURL)
	if err != nil {
		t.Fatalf("forgejoConfig() = %v", err)
	}
	tok := mintForgejoToken(t, signer, issuerURL, forgejoSubject, forgejoAudience, forgejoWorkflow, forgejoWorkflowRef)

	ctClient, eca := createCA(cfg, t)
	ctx := context.Background()
	srv, conn := setupGRPCForTest(t, cfg, ctClient, eca)
	defer func() { srv.Stop(); conn.Close() }()
	client := protobuf.NewCAClient(conn)

	// Attacker-controlled CSR: its subject and DNS SAN are NOT the pinned
	// identity.
	priv, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("GenerateKey() = %v", err)
	}
	csrTmpl := &x509.CertificateRequest{
		Subject:  pkix.Name{CommonName: "attacker.example.com"},
		DNSNames: []string{"attacker.example.com"},
	}
	derCSR, err := x509.CreateCertificateRequest(rand.Reader, csrTmpl, priv)
	if err != nil {
		t.Fatalf("CreateCertificateRequest() = %v", err)
	}
	pemCSR := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE REQUEST", Bytes: derCSR})

	resp, err := client.CreateSigningCertificate(ctx, &protobuf.CreateSigningCertificateRequest{
		Credentials: &protobuf.Credentials{
			Credentials: &protobuf.Credentials_OidcIdentityToken{OidcIdentityToken: tok},
		},
		Key: &protobuf.CreateSigningCertificateRequest_CertificateSigningRequest{
			CertificateSigningRequest: pemCSR,
		},
	})
	if err != nil {
		t.Fatalf("CreateSigningCertificate() = %v", err)
	}

	leafCert := verifyResponse(resp, eca, issuerURL, forgejoSubject, t)

	// SAN must be the token sub, not the CSR subject.
	otherName, err := cryptoutils.UnmarshalOtherNameSAN(leafCert.Extensions)
	if err != nil {
		t.Fatalf("no OtherName SAN: %v", err)
	}
	if otherName != forgejoSubject {
		t.Fatalf("SAN = %q, want pinned subject %q (CSR subject must NOT override)", otherName, forgejoSubject)
	}
	if len(leafCert.DNSNames) != 0 {
		t.Fatalf("CSR DNS SAN leaked into certificate: %v", leafCert.DNSNames)
	}
	if leafCert.Subject.CommonName != "" {
		t.Fatalf("CSR subject CommonName leaked into certificate: %q", leafCert.Subject.CommonName)
	}
	_ = certificate.OIDTokenSubject // ensure the certificate package is referenced for extension OIDs
}
