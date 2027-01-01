#!/bin/sh
# Upload the theme to the store and make it the active one. Shoppers see it at once.
# The previous theme stays in the store and can be applied again under Storefront > Themes.
exec "$(dirname "$0")/stencil.sh" publish
