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
	"fmt"

	"github.com/sigstore/fulcio/pkg/config"
	"github.com/sigstore/fulcio/pkg/identity"
	"github.com/sigstore/fulcio/pkg/identity/base"
)

type forgejoIssuer struct {
	identity.Issuer
}

// Issuer returns an identity.Issuer that matches tokens from the configured
// Forgejo Actions issuer URL (exact match) and authenticates them with the
// forgejo-subject contract.
func Issuer(issuerURL string) identity.Issuer {
	return &forgejoIssuer{base.Issuer(issuerURL)}
}

// Authenticate verifies the ID token signature (via identity.Authorize / the
// issuer's JWKS), then applies the forgejo-subject claim contract.
func (e *forgejoIssuer) Authenticate(ctx context.Context, token string, opts ...config.InsecureOIDCConfigOption) (identity.Principal, error) {
	idtoken, err := identity.Authorize(ctx, token, opts...)
	if err != nil {
		return nil, fmt.Errorf("authorizing forgejo-subject issuer: %w", err)
	}
	return PrincipalFromIDToken(ctx, idtoken)
}
