# Декларативные DNS-записи согласованной зоны (НЕ k8s-ресурс).
# Применяется оператором к авторитетному BIND9 (172.30.143.10, зона demo-pak.test,
# ADR-005/010). Видимость ограничена согласованным сегментом (не публичный DNS).
# FQDN фиксируются; TTL задан; тип A/AAAA/CNAME — по типу адреса входа.
zone: {{ dns_zone }}
ttl: {{ dns_ttl }}
authoritative: "172.30.143.10"
visibility: "agreed-segment-only"
records:
  - name: "{{ fulcio_name }}"
    fqdn: "{{ fulcio_fqdn }}"
    type: "{{ dns_fulcio_type }}"
    target: "{{ dns_fulcio_target }}"
  - name: "{{ rekor_name }}"
    fqdn: "{{ rekor_fqdn }}"
    type: "{{ dns_rekor_type }}"
    target: "{{ dns_rekor_target }}"
  - name: "{{ trust_name }}"
    fqdn: "{{ trust_fqdn }}"
    type: "{{ dns_trust_type }}"
    target: "{{ dns_trust_target }}"
