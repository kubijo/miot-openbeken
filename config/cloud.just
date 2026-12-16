import '../tools/just/prelude.just'

set working-directory := '..'

cloud := repo_root / 'devices/xiaomi/cloud'

# Log in to the Xiaomi cloud and query a model's firmware metadata with the saved session; see --help.
api *args:
    @{{ nix_dev }} python {{ quote(cloud / 'api.py') }} "$@"

# Save verified images from a saved regional response in the model's ref/ and update its catalog.
fetch *args:
    @{{ nix_dev }} python {{ quote(cloud / 'fetch.py') }} "$@"

# Download one firmware image by URL and published MD5 into a model's ref/; see --help.
download *args:
    @{{ nix_dev }} python {{ quote(cloud / 'manage.py') }} download "$@"
