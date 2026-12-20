# Declarative import blocks for existing hand-created Cloudflare DNS records
# (CODE-169: self-hosted Pangolin Integration API A and AAAA records).
# Remove in a follow-up cleanup PR once applied and verified clean.

import {
  to = module.ddlns_net.cloudflare_dns_record.this["pangolin_int_api_a"]
  id = "${local.dns.zones.ddlns_net.id}/24c6bc1c6c43aa3c6dd2455368c95f48"
}

import {
  to = module.ddlns_net.cloudflare_dns_record.this["pangolin_int_api_aaaa"]
  id = "${local.dns.zones.ddlns_net.id}/f220484b907e60be4d4e08b7b7e5d3e5"
}
