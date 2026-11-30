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

package forgejosubject

import (
	"context"
	"crypto/x509"
	"encoding/asn1"
	"encoding/json"
	"reflect"
	"testing"
	"unsafe"

	"github.com/coreos/go-oidc/v3/oidc"
	"github.com/sigstore/fulcio/pkg/config"
	"github.com/sigstore/sigstore/pkg/cryptoutils"
)

const (
	testIssuer      = "https://git.aiopslab.online/api/actions"
	testSubject     = "repo:aiopslab/otus-diplom:ref:refs/heads/main"
	testWorkflow    = "p8c-portal-forgejo-release.yml"
	testWorkflowRef = "aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main"
)

func testConfig() config.FulcioConfig {
	return config.FulcioConfig{
		OIDCIssuers: map[string]config.OIDCIssuer{
			testIssuer: {
				IssuerURL:   testIssuer,
				ClientID:    "sigstore",
				Type:        config.IssuerTypeForgejoSubject,
				Subject:     testSubject,
				Workflow:    testWorkflow,
				WorkflowRef: testWorkflowRef,
			},
		},
	}
}

func validClaims() map[string]any {
	return map[string]any{
		"iss":          testIssuer,
		"aud":          "sigstore",
		"sub":          testSubject,
		"repository":   "aiopslab/otus-diplom",
		"ref":          "refs/heads/main",
		"workflow":     testWorkflow,
		"workflow_ref": testWorkflowRef,
	}
}

func newToken(claims map[string]any) *oidc.IDToken {
	tok := &oidc.IDToken{
		Issuer:  claims["iss"].(string),
		Subject: claims["sub"].(string),
	}
	data, _ := json.Marshal(claims)
	withClaims(tok, data)
	return tok
}

// reflect hack because "claims" field is unexported by oidc IDToken
func withClaims(token *oidc.IDToken, data []byte) {
	val := reflect.Indirect(reflect.ValueOf(token))
	member := val.FieldByName("claims")
	pointer := unsafe.Pointer(member.UnsafeAddr())
	realPointer := (*[]byte)(pointer)
	*realPointer = data
}

func TestPrincipalFromIDToken(t *testing.T) {
	tests := map[string]struct {
		Claims            map[string]any
		Config            config.FulcioConfig
		ExpectedPrincipal *principal
		WantErr           bool
	}{
		`valid token authenticates with exact sub/workflow/workflow_ref`: {
			Claims: validClaims(),
			Config: testConfig(),
			ExpectedPrincipal: &principal{
				issuer:      testIssuer,
				subject:     testSubject,
				workflow:    testWorkflow,
				workflowRef: testWorkflowRef,
			},
			WantErr: false,
		},
		`issuer not configured must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["iss"] = "https://other.example.com"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`wrong sub must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["sub"] = "repo:aiopslab/otus-diplom:ref:refs/heads/dev"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`sub with event suffix must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["sub"] = "repo:aiopslab/otus-diplom:ref:refs/heads/main:event"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`missing workflow claim must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				delete(c, "workflow")
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`wrong workflow claim must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["workflow"] = "other-workflow.yml"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`workflow as name field (no extension) must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["workflow"] = "p8c-portal-forgejo-release"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`missing workflow_ref claim must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				delete(c, "workflow_ref")
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`wrong workflow_ref claim must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["workflow_ref"] = "aiopslab/otus-diplom/.forgejo/workflows/other-workflow.yml@refs/heads/main"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`same sub, different workflow (other workflow_ref) must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["workflow"] = "other-workflow.yml"
				c["workflow_ref"] = "aiopslab/otus-diplom/.forgejo/workflows/other-workflow.yml@refs/heads/main"
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`empty workflow claim must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["workflow"] = ""
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`empty workflow_ref claim must error`: {
			Claims: func() map[string]any {
				c := validClaims()
				c["workflow_ref"] = ""
				return c
			}(),
			Config:  testConfig(),
			WantErr: true,
		},
		`config without pinned Subject must error`: {
			Claims: validClaims(),
			Config: func() config.FulcioConfig {
				cfg := testConfig()
				iss := cfg.OIDCIssuers[testIssuer]
				iss.Subject = ""
				cfg.OIDCIssuers[testIssuer] = iss
				return cfg
			}(),
			WantErr: true,
		},
		`config without pinned Workflow must error`: {
			Claims: validClaims(),
			Config: func() config.FulcioConfig {
				cfg := testConfig()
				iss := cfg.OIDCIssuers[testIssuer]
				iss.Workflow = ""
				cfg.OIDCIssuers[testIssuer] = iss
				return cfg
			}(),
			WantErr: true,
		},
		`config without pinned WorkflowRef must error`: {
			Claims: validClaims(),
			Config: func() config.FulcioConfig {
				cfg := testConfig()
				iss := cfg.OIDCIssuers[testIssuer]
				iss.WorkflowRef = ""
				cfg.OIDCIssuers[testIssuer] = iss
				return cfg
			}(),
			WantErr: true,
		},
	}

	for name, test := range tests {
		t.Run(name, func(t *testing.T) {
			token := newToken(test.Claims)
			ctx := config.With(context.Background(), &test.Config)
			untyped, err := PrincipalFromIDToken(ctx, token)
			if err != nil {
				if !test.WantErr {
					t.Fatal("didn't expect error", err)
				}
				return
			}
			if err == nil && test.WantErr {
				t.Fatal("expected error but got none")
			}
			got, ok := untyped.(*principal)
			if !ok {
				t.Fatalf("got wrong principal type %T", untyped)
			}
			if *got != *test.ExpectedPrincipal {
				t.Errorf("got %+v expected %+v", *got, *test.ExpectedPrincipal)
			}
		})
	}
}

func TestName(t *testing.T) {
	p := &principal{subject: testSubject}
	if p.Name(context.Background()) != testSubject {
		t.Errorf("Name() = %q, want %q", p.Name(context.Background()), testSubject)
	}
}

func TestEmbed(t *testing.T) {
	p := &principal{issuer: testIssuer, subject: testSubject}
	var cert x509.Certificate
	if err := p.Embed(context.Background(), &cert); err != nil {
		t.Fatalf("Embed() = %v", err)
	}

	// The SAN must be an OtherName carrying the exact literal subject (no URI
	// construction). Verify via cryptoutils.UnmarshalOtherNameSAN.
	got, err := cryptoutils.UnmarshalOtherNameSAN(cert.ExtraExtensions)
	if err != nil {
		t.Fatalf("no OtherName SAN: %v", err)
	}
	if got != testSubject {
		t.Errorf("OtherName SAN = %q, want %q", got, testSubject)
	}

	// No URI SAN must be set.
	if len(cert.URIs) != 0 {
		t.Errorf("unexpected URI SANs: %v", cert.URIs)
	}
	if len(cert.EmailAddresses) != 0 || len(cert.DNSNames) != 0 {
		t.Errorf("unexpected DNS/email SANs")
	}

	// Issuer extension must carry the exact issuer.
	foundIssuer := false
	for _, ext := range cert.ExtraExtensions {
		if ext.Id.Equal(asn1.ObjectIdentifier{1, 3, 6, 1, 4, 1, 57264, 1, 8}) {
			var val string
			if _, err := asn1.Unmarshal(ext.Value, &val); err != nil {
				t.Fatalf("bad issuer extension: %v", err)
			}
			if val != testIssuer {
				t.Errorf("issuer extension = %q, want %q", val, testIssuer)
			}
			foundIssuer = true
		}
	}
	if !foundIssuer {
		t.Error("issuer extension not set")
	}
}

func TestEmbedEmptyIssuerFails(t *testing.T) {
	p := &principal{issuer: "", subject: testSubject}
	var cert x509.Certificate
	if err := p.Embed(context.Background(), &cert); err == nil {
		t.Error("expected error for empty issuer")
	}
}
