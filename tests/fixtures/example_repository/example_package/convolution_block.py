"""
Example convolution block of the fixture repository, whose method count_residual_additions the code scene of the
smoke storyboard excerpts by its name, so that the tests check the Python excerpts and the reference chips.
"""


class ConvolutionBlock:
    """
    Stack of convolution layers with optional residual shortcuts, reduced to the counts the smoke storyboard shows.
    """

    # Layers of a residual pair, quoted by the code scene of the smoke storyboard as a {{constant:...}} placeholder
    PAIR_LAYERS = 2

    def __init__(self, number_layers: int, residual: bool, residual_parity: int) -> None:
        """
        Keeps the layer count and the placement of the residual shortcuts of the block.

        Args:
            number_layers (int): The layers of the block.
            residual (bool): Whether the block adds residual shortcuts.
            residual_parity (int): 0 when the first pair closes at the second layer, 1 at the third.
        """
        self.number_layers = number_layers
        self.residual = residual
        self.residual_parity = residual_parity

    def count_residual_additions(self) -> int:
        """
        Counts the shortcut additions of the block, one at every layer closing a residual pair.

        Returns:
            int: The number of shortcut additions, 0 without the residual shortcuts.
        """
        # Count the layers closing a pair, the parity deciding where the pairs close
        return sum(1 for layer_index in range(self.number_layers)
                   if self.residual and layer_index % 2 == (1 - self.residual_parity) and layer_index != 0)
