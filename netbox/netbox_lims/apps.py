from netbox.plugins import PluginConfig

class NetboxLIMSConfig(PluginConfig):
    name = "netbox_lims"
    verbose_name = "LIMS Dashboard"
    base_url = "lims"