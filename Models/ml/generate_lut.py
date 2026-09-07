import math

def generate_exp_mem():
    LUT_SIZE = 512
    SHIFT = 16
    SCALE = 1 << SHIFT

    filename = "exp_lut.mem"
    with open(filename, "w") as f:
        for i in range(LUT_SIZE):
            # Hardware index mapping: index = (Z >> 11) + 256
            z = (i - 256) / 32.0 
            
            # Calculate e^z
            exp_z = math.exp(z)
            
            # Convert to Q16.16 fixed-point integer
            fixed_exp = int(round(exp_z * SCALE))
            
            # Format as an 8-character, 32-bit Hex string (e.g., 00010000)
            # Masking with 0xFFFFFFFF ensures safe 32-bit conversion
            hex_val = f"{fixed_exp & 0xFFFFFFFF:08X}"
            f.write(hex_val + "\n")
            
    print(f"[SUCCESS] Generated {filename} with {LUT_SIZE} values.")

if __name__ == '__main__':
    generate_exp_mem()